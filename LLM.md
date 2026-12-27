# ad-AgentGateway: notes for an AI assistant

Read this with [README.md](README.md). The general workflow (backup first, one app per edit, ask when unsure, no commit or push unasked) is in the [Pythm_AppdaemonApps LLM guide](https://github.com/Pythm/Pythm_AppdaemonApps/blob/master/LLM_GUIDE.md).

## What the app does

Other AppDaemon apps call `request(...)` on this app with a list of choices. It asks an agent over an OpenAI-compatible API, validates the answer and calls the app back. It controls nothing, reads no entities and fires no events. It is only useful together with an app that calls it, for example [ElectricalManagement](https://github.com/Pythm/ad-ElectricalManagement) (`kind` `charge_error`) or [ModeManagement](https://github.com/Pythm/ad-ModeManagement) 0.4.0 or later (`sensor_triggered`, `door_not_locked`). Both name this app in their key `agent_gateway`.

Apps can also call `ask(...)` with a question in free text and get a text back, for example [`ask_agent`](https://github.com/Pythm/Pythm_AppdaemonApps#ask_agent). The text comes from a person and is an instruction to the agent, unlike `context` in `request`, which is data. The answer is for showing, not for acting on.

## Config (apps.yaml)

```yaml
agent_gateway:
  module: agentGateway
  class: AgentGateway
  url: http://192.0.2.10:8642/v1        # required, ends with /v1
  model: hermes-agent                   # required
  # everything below is optional
  api_key: !secret agent_api_key        # leave out for a server without a key
  timeout_minutes: 15                   # 1 to 18
  max_concurrent: 2                     # 1 to 4
  max_requests_per_day: 50              # 1 or more
  notify_app: notify_mobiles            # an app name, also under dependencies
  notify_receiver:                      # with notify_app: its receiver names. Without: notify services
    - Person1
  HASS_namespace: default               # for the notify services
  options:
    - dry_run
  dependencies:
    - notify_mobiles
```

Unknown keys are ignored. An invalid value stops the app with one ERROR that names the key. Apps that ask then use their default.

## ALWAYS ask the user

- The URL and the model name of the agent. `{url}/models` lists the names. Never guess an address.
- Who gets the notifications about failures and the daily limit. With `notify_app` the names must match a `person` in that app: a name that matches nobody gets nothing. `notify_mobiles` 0.4.0 or newer logs a WARNING the first time, an older version logs nothing.
- Which apps may ask the agent. Add `agent_gateway` only to those.
- What they count as critical for each `kind`, so they can write it in the agent's own instructions. With a camera picture the instruction starts with "look at the picture first", and the agent needs the address of Home Assistant, because the snapshot path has no host.
- Whether they know that the API key gives access to all the agent's tools, often including a terminal, and that the questions go to the agent's model provider.

## Rules for the assistant

- Never write the API key in the YAML, in the chat or in a log. It goes in `secrets.yaml`, and the user puts it there.
- Start with `dry_run`. Remove it only when the user says so.
- Add `dependencies` only for apps that exist in the configuration.
- Standing instructions ("do not wake me on weekends") belong in the agent, not in this app. There is no key for them. Without them the agent often answers from the question alone and does not open a calendar or other tools.
- Check the log after a change: `Agent gateway <version> is ready.` and no ERROR.

## Behaviour to know, do not "fix"

- No retry. The agent can have acted on the question already.
- The time in the queue counts against the timeout. `timeout_minutes` is at most 18 because callers can give up after 20 minutes. A caller can ask for a shorter time with `timeout_seconds`.
- The callback runs in the gateway's thread. The caller hands it over with `run_in(..., 0)`.
- A reload drops pending questions without a callback. Callers that must act have a timer of their own.
- For `request`, exactly one JSON object with a `decision` is accepted. Text or a code block around it is fine. Two decisions are invalid.
- `finish_reason` `error` and `cancelled` are failures. `length` is judged by the answer itself.
- The gateway's own two notifications (daily limit, 3 questions without a valid answer) wait for the daytime with `notify_mobiles` 0.4.0 or newer (`deliver='daytime'`). An older version and the Home Assistant notify services send them at once.
- The gateway sends text only. For a picture, the calling app gives the camera entity and the path of a saved snapshot, and the agent fetches it itself. The user tells the agent how, in the agent: `context={'camera': 'camera.driveway', 'snapshot': '/local/snapshots/driveway.jpg', 'message': text}`.
- `dry_run` questions count towards the daily limit and the failure count.
- Open calls are closed with `socket.shutdown()`. `close()` alone does not wake the waiting thread, and AppDaemon would then hang when it stops.

## Files

| File | Content |
|---|---|
| `apps/AgentGateway/agentGateway.py` | The app: `request()`, `ask()`, queue, timers, HTTP call, notifications |
| `apps/AgentGateway/agentGateway_config.py` | The configuration keys, defaults and limits |
| `apps/AgentGateway/agentGateway_answer.py` | The prompts, the request checks and the answer validation |

## Log lines

| Line | Meaning |
|---|---|
| `Agent gateway 0.1.0 is ready.` (INFO) | Started. With `dry_run` the line says so. |
| `<app> asked '<kind>': <decision> after <n> s. Reason: ...` (INFO) | A valid answer. `Values:` and `New text:` are added when the agent gave them. |
| `dry_run: <app> asked '<kind>': would have chosen <decision> ...` (INFO) | A valid answer that was only logged. |
| `<app> asked '<kind>': <default> (default) after <n> s. No valid answer: <why>` (WARNING) | The app got its default. `no answer in time`: the timeout. `HTTP status 401`: wrong key. `ConnectionRefusedError` or a timeout: wrong address, a firewall, or the agent is down. |
| `<app> asked a question: answered after <n> s. Answer: ...` (INFO) | The answer to a question in free text, at most 1000 characters of it. |
| `<app> asked a question: no answer after <n> s. No valid answer: <why>` (WARNING) | As above, for a question in free text. |
| `... The daily limit of <n> questions is reached.` (WARNING) | Raise `max_requests_per_day`, or find the app that asks too often. |
| `Not started, the configuration has errors. <key>: ...` (ERROR) | Fix the key. |
| `Unknown option '<x>' is ignored.` (WARNING) | A typo under `options`. |
| `notify_app '<name>' is not running. Not sent: ...` (WARNING) | Wrong name, or the notify app failed to start. |
| `...: the callback of the app failed: ...` (ERROR) | A fault in the app that asked. |
