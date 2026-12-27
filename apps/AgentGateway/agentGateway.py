"""AgentGateway: lets other AppDaemon apps ask an AI agent to choose between the options they offer, or to
    answer a question in free text.

    The gateway asks the agent over an OpenAI-compatible API, validates the answer and gives it back to the
    app. The app acts on it, never the gateway. Without a valid answer the app gets its own default.

    @Pythm / https://github.com/Pythm
"""
from __future__ import annotations

__version__ = "0.1.0"

import http.client
import json
import socket
import time
import uuid
from collections import deque
from dataclasses import dataclass
from typing import Any, Callable
from urllib.parse import urlsplit

from appdaemon import adbase as ad
from pydantic import ValidationError

from agentGateway_answer import (
    SYSTEM_PROMPT, AnswerError, build_ask_prompt, build_user_message, check_ask, check_request, one_line,
    parse_answer, parse_text, read_completion,
)
from agentGateway_config import KNOWN_OPTIONS, AgentGatewayConfig, describe_errors

CONNECT_TIMEOUT = 10            # seconds
READ_TIMEOUT_MARGIN = 30        # seconds after the deadline. The deadline timer is the real limit
RESPONSE_MAX = 1024 * 1024      # bytes
FAILURES_BEFORE_NOTIFY = 3


@dataclass(eq=False)
class Question:
    """ One question from an app, until it has its answer. """
    request_id: str
    source: str
    kind: str | None                # None for ask()
    choices: list | None            # None for ask(): the answer is free text
    default: str | None
    values: dict | None
    system_message: str
    user_message: str
    timeout: float
    callback: Callable | None       # None when the app has its decision
    started: float = 0.0
    timer: Any = None

    @property
    def fallback(self) -> str:
        """ What the app gets without a valid answer, for the log. """
        return 'no answer' if self.choices is None else f'{self.default} (default)'

    def __str__(self) -> str:
        return f"{self.source} asked a question" if self.choices is None else f"{self.source} asked '{self.kind}'"

    __repr__ = __str__


class AgentCall:
    """ One HTTP call to the agent. run() is used in a worker thread, abort() from any thread. """

    def __init__(self, request_id: str, url: str, api_key: str | None, body: bytes, deadline: float) -> None:
        self.request_id = request_id
        self.url = url
        self.api_key = api_key
        self.body = body
        self.deadline = deadline
        self.aborted = False
        self.sock = None

    def run(self) -> dict:
        """ Never raises, so the result always comes back to the app. """
        result = {'request_id': self.request_id, 'content': None, 'error': None}
        try:
            result['content'] = self._post()
        except Exception as e:
            result['error'] = str(e) if isinstance(e, AnswerError) else f"{type(e).__name__}: {e}"
        return result

    def _post(self) -> str:
        parts = urlsplit(self.url)
        connection_class = http.client.HTTPSConnection if parts.scheme == 'https' else http.client.HTTPConnection
        connection = connection_class(parts.hostname, parts.port, timeout=CONNECT_TIMEOUT)
        headers = {'Content-Type': 'application/json', 'Accept': 'application/json'}
        if self.api_key:
            headers['Authorization'] = f'Bearer {self.api_key}'
        try:
            connection.connect()
            # Kept here because http.client drops its own reference before the body is read when the server
            # closes the connection after the response.
            self.sock = connection.sock
            if self.aborted:
                raise AnswerError("closed")
            self.sock.settimeout(max(self.deadline - time.monotonic(), 0) + READ_TIMEOUT_MARGIN)
            connection.request('POST', f'{parts.path}/chat/completions', body=self.body, headers=headers)
            response = connection.getresponse()
            body = response.read(RESPONSE_MAX + 1)
            if response.status != 200:
                text = one_line(body.decode('utf-8', 'replace'), 200)
                raise AnswerError(f"HTTP status {response.status}: {text}")
            if len(body) > RESPONSE_MAX:
                raise AnswerError("the response is too large")
            return read_completion(body)
        finally:
            connection.close()

    def abort(self) -> None:
        """ Ends the call at once. Closing the socket does not wake a thread that waits for the response,
            shutdown does. The worker then closes the connection. """
        self.aborted = True
        sock = self.sock
        if sock is None:
            return      # not connected yet: run() sees the flag before it sends anything
        try:
            sock.shutdown(socket.SHUT_RDWR)
        except OSError:
            pass        # closed already


class AgentGateway(ad.ADBase):
    """ Apps call request() or ask(). Everything after that runs in this app's own thread, except the HTTP calls. """

    def initialize(self) -> None:
        self.ADapi = self.get_ad_api()

        self._running = False
        self._questions: dict[str, Question] = {}       # without an answer from the agent yet
        self._queue: deque[str] = deque()               # request ids that wait for a free slot
        self._calls: dict[str, AgentCall] = {}          # open calls, one slot each
        self._count_date = None
        self._count = 0
        self._limit_notified = False
        self._failures = 0
        self._failures_notified = False

        try:
            self.cfg = AgentGatewayConfig(**self.args)
        except ValidationError as e:
            self.ADapi.log(f"Not started, the configuration has errors. {describe_errors(e)}", level='ERROR')
            return

        for option in self.cfg.options:
            if option not in KNOWN_OPTIONS:
                self.ADapi.log(f"Unknown option '{option}' is ignored.", level='WARNING')
        self._running = True
        mode = " dry_run: apps get their default, the answers are only logged." if self.cfg.dry_run else ""
        self.ADapi.log(f"Agent gateway {__version__} is ready.{mode}", level='INFO')

    def terminate(self) -> None:
        """ Closes the open calls, otherwise they hold back a stop of AppDaemon. Pending questions are dropped
            without a callback. Runs in another thread than the callbacks. """
        self._running = False
        for call in list(getattr(self, '_calls', {}).values()):
            call.abort()

    # ------------------------------------------------------------------------------------ for other apps

    def request(self, source: str, kind: str, context: dict, choices: list, default: str, callback: Callable,
                values: dict | None = None, timeout_seconds: float | None = None) -> None:
        """ Ask the agent to choose one of `choices`. Returns at once.

            callback(decision, extra) is called once, in the gateway's thread: hand it over to your own thread,
            for example with run_in(..., 0). `decision` is always one of `choices`, and `default` when there is
            no valid answer. `extra` is a dict with `answered` (True when the agent decided) and, when they
            exist, `reason`, `message` (a new text) and `values`.

            values: {choice: {name: spec}}, the values you need together with a choice. Specs:
            {'type': 'number', 'min': 16, 'max': 24}, {'type': 'option', 'options': ['eco', 'comfort']},
            {'type': 'on_off'} and {'type': 'time'} (HH:MM).
            timeout_seconds: can only shorten `timeout_minutes` from the configuration.

            Raises ValueError for wrong arguments and RuntimeError when the gateway is not running. After a
            reload of the gateway the callback of a pending question never comes, so keep a timer of your own.
        """
        if not getattr(self, '_running', False):
            raise RuntimeError("the agent gateway is not running")
        check_request(source, kind, context, choices, default, values)
        if not callable(callback):
            raise ValueError("callback must be callable")
        timeout = self._timeout(timeout_seconds)
        request_id = uuid.uuid4().hex
        user_message = build_user_message(request_id, source, kind, context, choices, default, values)
        question = Question(
            request_id=request_id, source=source, kind=kind, choices=list(choices), default=default,
            # The same snapshot as the agent gets, so later changes in the caller's dict do not matter
            values=json.loads(user_message)['values'], system_message=SYSTEM_PROMPT,
            user_message=user_message, timeout=timeout, callback=callback,
        )
        self.ADapi.run_in(self._start, 0, question=question)

    def ask(self, source: str, text: str, callback: Callable, max_length: int | None = None,
            timeout_seconds: float | None = None) -> None:
        """ Send a question in free text, for example one a person wrote. Returns at once.

            callback(answer, extra) is called once, in the gateway's thread like for request(). `answer` is the
            text from the agent, or None without one. `extra` has `answered`, and `reason` when there is no answer.

            max_length: the agent is asked to keep the answer shorter than this. It can still be longer, and is
            not cut here.
            timeout_seconds and the exceptions are the same as for request().
        """
        if not getattr(self, '_running', False):
            raise RuntimeError("the agent gateway is not running")
        check_ask(source, text, max_length)
        if not callable(callback):
            raise ValueError("callback must be callable")
        timeout = self._timeout(timeout_seconds)
        request_id = uuid.uuid4().hex
        question = Question(
            request_id=request_id, source=source, kind=None, choices=None, default=None, values=None,
            system_message=build_ask_prompt(request_id, max_length), user_message=text.strip(), timeout=timeout,
            callback=callback,
        )
        self.ADapi.run_in(self._start, 0, question=question)

    def _timeout(self, timeout_seconds: float | None) -> float:
        timeout = self.cfg.timeout_minutes * 60
        if timeout_seconds is None:
            return timeout
        if isinstance(timeout_seconds, bool) or not isinstance(timeout_seconds, (int, float)) \
                or not timeout_seconds > 0:
            raise ValueError("timeout_seconds must be a number above 0")
        return min(timeout, timeout_seconds)

    # -------------------------------------------------------------------------------------- request flow

    def _start(self, **kwargs) -> None:
        if not self._running:
            return
        question = kwargs['question']
        question.started = time.monotonic()
        if not self._within_daily_limit(question):
            return
        self._questions[question.request_id] = question
        question.timer = self.ADapi.run_in(self._deadline, question.timeout, request_id=question.request_id)
        self._queue.append(question.request_id)
        if self.cfg.dry_run:
            self._reply(question, question.default, {'answered': False, 'reason': 'dry_run'})
        self._send_next()

    def _send_next(self) -> None:
        """ Sends waiting questions while there are free slots. """
        while self._running and self._queue and len(self._calls) < self.cfg.max_concurrent:
            question = self._questions.get(self._queue.popleft())
            if question is None:
                continue        # its time ran out in the queue
            body = json.dumps({
                'model': self.cfg.model,
                'stream': False,
                'messages': [
                    {'role': 'system', 'content': question.system_message},
                    {'role': 'user', 'content': question.user_message},
                ],
            }).encode()
            call = AgentCall(question.request_id, self.cfg.url, self.cfg.api_key, body,
                             question.started + question.timeout)
            self._calls[question.request_id] = call
            if not self._running:
                call.abort()    # terminate() ran while the call was made
            self.ADapi.submit_to_executor(self._work, call)

    def _work(self, call: AgentCall) -> None:
        """ Runs in a worker thread. Hands the result over itself: with submit_to_executor(callback=...)
            AppDaemon logs an ERROR when the app was reloaded while the call was open. """
        result = call.run()
        if self._running:
            self.ADapi.run_in(self._call_done, 0, result=result)

    def _call_done(self, **kwargs) -> None:
        if not self._running:
            return      # closed by terminate()
        result = kwargs['result']
        request_id = result['request_id']
        self._calls.pop(request_id, None)
        question = self._questions.get(request_id)
        if question is not None:        # otherwise the deadline was first
            if result['error'] is not None:
                self._finish(question, error=result['error'])
            else:
                try:
                    if question.choices is None:
                        decision, extra = parse_text(result['content']), {}
                    else:
                        decision, extra = parse_answer(result['content'], question.choices, question.values)
                except AnswerError as e:
                    self._finish(question, error=str(e))
                else:
                    self._finish(question, decision=decision, extra=extra)
        self._send_next()

    def _deadline(self, **kwargs) -> None:
        question = self._questions.get(kwargs['request_id'])
        if question is None or not self._running:
            return
        question.timer = None
        call = self._calls.pop(question.request_id, None)
        if call is not None:
            call.abort()
        self._finish(question, error="no answer in time")
        self._send_next()

    def _finish(self, question: Question, decision: str | None = None, extra: dict | None = None,
                error: str | None = None) -> None:
        """ The end of a question, with a decision from the agent or an error. """
        del self._questions[question.request_id]
        if question.timer is not None:
            self.ADapi.cancel_timer(question.timer, silent=True)
        seconds = round(time.monotonic() - question.started)
        prefix = 'dry_run: ' if self.cfg.dry_run else ''

        if error is not None:
            error = self._without_key(error)
            self._reply(question, question.default, {'answered': False, 'reason': error})
            self.ADapi.log(f"{prefix}{question}: {question.fallback} after {seconds} s. "
                           f"No valid answer: {error}", level='WARNING')
            self._count_failure(error)
            return

        self._reply(question, decision, dict(extra, answered=True))
        if question.choices is None:
            line = f"{prefix}{question}: answered after {seconds} s. Answer: {one_line(decision, 1000)}"
        else:
            text = f"would have chosen {decision}" if self.cfg.dry_run else decision
            line = f"{prefix}{question}: {text} after {seconds} s. Reason: {extra.get('reason', 'none given')}"
        if 'values' in extra:
            line += f" Values: {extra['values']}"
        if 'message' in extra:
            line += f" New text: {one_line(extra['message'], 1000)}"
        self.ADapi.log(self._without_key(line), level='INFO')
        self._failures = 0
        self._failures_notified = False

    def _reply(self, question: Question, decision: str | None, extra: dict) -> None:
        """ Gives the app its decision, once. """
        callback, question.callback = question.callback, None
        if callback is None:
            return
        try:
            callback(decision, extra)
        except Exception as e:
            self.ADapi.log(f"{question}: the callback of the app failed: {type(e).__name__}: {e}", level='ERROR')

    def _without_key(self, text: str) -> str:
        """ A server can repeat the key in an error message. It never goes to the log. """
        return text.replace(self.cfg.api_key, '***') if self.cfg.api_key else text

    # ------------------------------------------------------------------------------ limits and notifications

    def _within_daily_limit(self, question: Question) -> bool:
        today = self.ADapi.get_now().date()
        if today != self._count_date:
            self._count_date = today
            self._count = 0
            self._limit_notified = False
        if self._count < self.cfg.max_requests_per_day:
            self._count += 1
            return True

        limit = self.cfg.max_requests_per_day
        self._reply(question, question.default, {'answered': False, 'reason': 'daily limit reached'})
        self.ADapi.log(f"{question}: {question.fallback}. The daily limit of {limit} questions is reached.",
                       level='WARNING')
        if not self._limit_notified:
            self._limit_notified = True
            self._notify(f"The daily limit of {limit} questions to the agent is reached. Apps use their default "
                         f"for the rest of the day. The last question was from {question.source}.")
        return False

    def _count_failure(self, error: str) -> None:
        self._failures += 1
        if self._failures >= FAILURES_BEFORE_NOTIFY and not self._failures_notified:
            self._failures_notified = True
            self._notify(f"No valid answer from the agent {self._failures} times in a row. Apps use their default. "
                         f"Last error: {error}")

    def _notify(self, message: str) -> None:
        """ Sends to notify_receiver, also when nobody is home. A notify app can hold it until the daytime. """
        title = "Agent gateway"
        data = {'clickAction': 'noAction'}
        try:
            if self.cfg.notify_app:
                notify_app = self.ADapi.get_app(self.cfg.notify_app)
                if notify_app is None:
                    self.ADapi.log(f"notify_app '{self.cfg.notify_app}' is not running. Not sent: {message}",
                                   level='WARNING')
                    return
                notify_app.send_notification(
                    message=message, message_title=title, message_recipient=self.cfg.notify_receiver,
                    also_if_not_home=True, deliver='daytime', data=data,
                )
                return
            if not self.cfg.notify_receiver:
                self.ADapi.log(message, level='WARNING')
                return
            for receiver in self.cfg.notify_receiver:
                self.ADapi.call_service(f'notify/{receiver}', namespace=self.cfg.HASS_namespace,
                                        title=title, message=message, data=data)
        except Exception as e:
            self.ADapi.log(f"The notification failed ({type(e).__name__}: {e}). Not sent: {message}", level='WARNING')
