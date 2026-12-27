# ad-AgentGateway

**An AppDaemon app that lets your other apps ask an AI agent to make a decision, when Home Assistant sensors alone cannot tell what is right.**

> 🤖 **Set up with an AI assistant:** [LLM.md](LLM.md) describes the configuration of this app, and the [LLM guide](https://github.com/Pythm/Pythm_AppdaemonApps/blob/master/LLM_GUIDE.md) has the general workflow.

> ☕ **Free to use, not free to make.** If this app is useful to you, a small [donation](https://github.com/sponsors/Pythm) helps cover the costs and keeps me maintaining and developing it.

An app sends a question with the choices it accepts. The gateway asks your agent, checks the answer and gives it back. **The app does the acting, never the gateway**, and without a valid answer the app uses its own default.

Example: [ElectricalManagement](https://github.com/Pythm/ad-ElectricalManagement) sees that a car does not start to charge in the middle of the night. The agent can look in your calendar and decide if this is worth a critical notification, a normal one, or none. [ModeManagement](https://github.com/Pythm/ad-ModeManagement) 0.4.0 or later can ask if a triggered alarm sensor, or a door that did not lock, is critical.

An app can also send a question in free text and get a text back. [`ask_agent`](https://github.com/Pythm/Pythm_AppdaemonApps#ask_agent) in Pythm_AppdaemonApps does this with a button and a text field in Home Assistant. It is also an easy way to test that the gateway reaches your agent.

The gateway does nothing by itself. You need an app that uses it, and an agent with an OpenAI-compatible API (`/v1/chat/completions`), for example [Hermes Agent](https://hermes-agent.nousresearch.com/docs/user-guide/features/api-server). A plain model server works too, but it only knows what the app sends.

---

## ⚠️ Read this first

- **The API key gives access to everything the agent can do.** For an agent with tools this often includes a terminal. Keep the key in `secrets.yaml`, and let only the AppDaemon host reach the agent's port.
- **Plain `http` sends the key unencrypted.** Use it only on a network you trust, otherwise use `https`.
- **The question is sent to the agent, and on to the model provider it uses.** It holds what the app knows, for example sensor states and the notification text.
- **Text in the question can influence the agent.** The gateway limits what the calling app does: only a choice the app offered, with values inside its limits. An answer in free text has no such limit, so an app should only show it. The gateway does not limit what the agent does with its own tools.

---

## 🛠️ Installation

1. Clone the repository into your AppDaemon `apps` directory:

   ```bash
   git clone https://github.com/Pythm/ad-AgentGateway.git /path/to/appdaemon/apps/AgentGateway
   ```

2. Put the API key of the agent in `secrets.yaml`:

   ```yaml
   agent_api_key: your-key
   ```

3. Add the app to your configuration. Start with `dry_run`: the agent is asked, its answers are only logged, and your apps behave as before.

With a notify app, for example `notify_mobiles` from [Pythm_AppdaemonApps](https://github.com/Pythm/Pythm_AppdaemonApps), `notify_receiver` holds the names that app uses for its receivers (`person` in `notify_mobiles`):

```yaml
agent_gateway:
  module: agentGateway
  class: AgentGateway
  url: http://192.0.2.10:8642/v1
  api_key: !secret agent_api_key
  model: hermes-agent
  notify_app: notify_mobiles
  notify_receiver:
    - Person1
  options:
    - dry_run
  dependencies:
    - notify_mobiles
```

Without a notify app, `notify_receiver` holds Home Assistant notify services without `notify.`:

```yaml
agent_gateway:
  module: agentGateway
  class: AgentGateway
  url: http://192.0.2.10:8642/v1
  api_key: !secret agent_api_key
  model: hermes-agent
  notify_receiver:
    - mobile_app_your_phone
  options:
    - dry_run
```

Only list an app under `dependencies` when it exists in your configuration, otherwise apps can fail to start, and there may be no error in the log.

4. Name the gateway in the app that asks. For ElectricalManagement and ModeManagement that is `agent_gateway: agent_gateway`, and the same name under `dependencies`.
5. Tell the **agent** what matters to you, for example when it may wake you. The gateway has no setting for this: it sends the question and the reply format, nothing else. An agent often decides from the question alone, so say it when it must look somewhere first, for example: "When an app asks about `charge_error`, check my calendar for tomorrow before you decide." When the question has a camera picture, tell it to look at the picture first. ModeManagement has [a text you can copy](https://github.com/Pythm/ad-ModeManagement#-let-an-ai-agent-decide-what-is-critical).
6. Read the answers in the log. Remove `dry_run` when you trust them.

---

## 🔧 Configuration

| Key | Required | Default | Description |
| --- | --- | --- | --- |
| `url` | Yes | | The API root of the agent, ending with `/v1`. The app adds `/chat/completions`. |
| `model` | Yes | | Model name to send. `{url}/models` lists the names the agent knows. |
| `api_key` | No | *None* | Sent as a Bearer token. Leave it out for a local server without a key. |
| `timeout_minutes` | No | `15` | How long an app waits for an answer, `1` to `18`. |
| `max_concurrent` | No | `2` | Questions sent at the same time, `1` to `4`. The rest wait in a queue while their timeouts run. |
| `max_requests_per_day` | No | `50` | Above this, apps get their default for the rest of the day. |
| `notify_app` | No | *None* | Name of the app that sends notifications. |
| `notify_receiver` | No | *None* | Who gets the gateway's own notifications. Names in the notify app, or notify services without one. |
| `HASS_namespace` | No | `default` | Home Assistant namespace for the notify services. |
| `options` | No | *None* | `dry_run`: ask the agent and log the answer, but give the app its default. An app that asks in free text gets no answer. |

`log: <name>` is AppDaemon's own setting and sends the log lines to one of your user logs. Every question gives one line.

---

## 🔄 How it behaves

| Situation | What happens |
| --- | --- |
| Valid answer in time | The app gets the decision, and any new text, values and reason. |
| No answer in time | The app gets its default. The connection to the agent is closed, and a late answer is ignored. |
| Agent down, an error or an invalid answer | The app gets its default at once. No retry, so the agent never handles the same question twice. |
| Daily limit reached | The app gets its default at once. One notification that day. |
| 3 questions in a row without a valid answer | One notification, and no more until the agent has answered again. |
| AppDaemon restarts, or the gateway reloads | Open connections are closed and pending questions dropped, without an answer to the app. The daily count and the failure count start again from 0. |
| `dry_run` | The app gets its default at once. The answer is only logged. |

- The two notifications are sent also when nobody is home. Without a receiver they are WARNING lines in the log.
- With `notify_mobiles` 0.4.0 or newer as `notify_app`, the two notifications wait for the daytime. An older version and the Home Assistant notify services send them at once.
- Every question starts a new conversation. The agent does not see earlier questions unless it remembers them itself.
- A closed connection does not always stop the agent. It can finish its work, but the answer is not used.
- Redirects are not followed, and proxy settings from environment variables are not used.

---

## 🧩 Use it from your own app

Get the gateway by name and call `request`. It returns at once, and `callback(decision, extra)` comes later.

```python
from appdaemon import adbase as ad


class WindowReminder(ad.ADBase):

    def initialize(self):
        self.ADapi = self.get_ad_api()
        self.ADapi.listen_state(self.window_open, self.args['window'], new='on', duration=1800)

    def window_open(self, entity, attribute, old, new, **kwargs):
        text = 'The window has been open for 30 minutes.'

        def callback(decision, extra):
            # Runs in the thread of the gateway: hand over to the thread of this app
            self.ADapi.run_in(self.decided, 0, decision=decision, extra=extra, text=text)

        try:
            gateway = self.ADapi.get_app(self.args['agent_gateway'])
            gateway.request(
                source=self.name,
                kind='window_open',
                context={'window': entity, 'message': text},
                choices=['notify', 'skip'],
                default='notify',
                callback=callback,
            )
        except Exception as e:
            self.ADapi.log(f'The agent gateway can not be used: {e}', level='WARNING')
            self.decided(decision='notify', extra={}, text=text)

    def decided(self, **kwargs):
        if kwargs['decision'] == 'skip':
            return
        self.ADapi.call_service(self.args['notify'], message=kwargs['extra'].get('message', kwargs['text']))
```

`request(source, kind, context, choices, default, callback, values=None, timeout_seconds=None)`

| Argument | Description |
| --- | --- |
| `source` | The name of your app. |
| `kind` | What the question is about. Use the same text every time, so you can give the agent instructions for it. |
| `context` | A dict with what your app knows. Put your notification text in `message` if the agent may replace it. |
| `choices` | List of texts. The agent can only pick one of these. |
| `default` | The choice your app would make without an agent. |
| `callback` | Called once with `decision` and `extra`. |
| `values` | Optional. The values you need together with a choice, see below. |
| `timeout_seconds` | Optional. Can only shorten `timeout_minutes`. |

`extra` is a dict. `answered` is `True` when the decision came from the agent. `reason`, `message` (a new text, at most 1000 characters) and `values` are there when they exist.

- Wrong arguments raise `ValueError`, and a gateway that is not running raises `RuntimeError`. Catch both and use your default.
- After a reload of the gateway, the callback of a pending question never comes. If your app must act, start a timer of its own, longer than 18 minutes.

### Let the agent look at a picture

The gateway sends text only. Give the camera entity and the path of a saved snapshot in `context`, and the agent fetches the picture itself.

```python
gateway.request(
    source=self.name,
    kind='motion_while_away',
    context={
        'sensor': 'binary_sensor.driveway_motion',
        'camera': 'camera.driveway',
        'snapshot': '/local/snapshots/driveway.jpg',
        'message': 'Motion in the driveway.',
    },
    choices=['notify_critical', 'notify_normal'],
    default='notify_normal',
    callback=callback,
    timeout_seconds=90,
)
```

- Save the snapshot before you ask. A picture the agent takes later can miss what happened.
- `/local/...` is the `www` folder of Home Assistant. Anyone who can reach Home Assistant and knows the path can open the file without logging in.
- The path has no host. The agent needs the address of your Home Assistant and a tool that can fetch and see pictures. Tell it in its own instructions to look at the picture before it decides.
- Do not let an important alert wait for the answer. Send the normal notification first, and send it again as critical if the agent says so.

### Ask for values

`values` says which values belong to which choice. When the agent picks a choice with values, all of them must be there and valid, otherwise your app gets its default.

```python
gateway.request(
    source=self.name,
    kind='evening_temperature',
    context={'indoor': 20.5, 'outdoor': -4},
    choices=['set_temperature', 'set_mode', 'keep'],
    default='keep',
    callback=callback,
    values={
        'set_temperature': {'temperature': {'type': 'number', 'min': 16, 'max': 24}},
        'set_mode': {'mode': {'type': 'option', 'options': ['eco', 'comfort']}},
    },
)
```

A valid answer can then give `decision` `'set_temperature'` and `extra['values']` `{'temperature': 21}`.

| Type | Needs | Valid answer |
| --- | --- | --- |
| `number` | `min` and `max` | A number from `min` to `max` |
| `option` | `options`, a list of texts | One of the options |
| `on_off` | | `on` or `off` |
| `time` | | `HH:MM`, 24-hour |

### Ask in free text

`ask(source, text, callback, max_length=None, timeout_seconds=None)` sends a text as it is, for example a question a person wrote, and gives the answer as text. The queue, the timeout and the daily limit are the same as for `request`, and it raises the same errors.

```python
def callback(answer, extra):
    if answer is None:
        self.ADapi.log(f"No answer: {extra['reason']}")
    else:
        self.ADapi.log(answer)

gateway.ask(source=self.name, text='When is the next bin collection?', callback=callback, max_length=255)
```

- `callback` is called once, in the thread of the gateway. `answer` is `None` when there is no answer, and with `dry_run`.
- `max_length` asks the agent for a shorter answer. The answer can still be longer, and the gateway does not cut it.
- The text is an instruction to the agent, with all the tools it has. Only send text from people you trust with that, never text from outside, like an e-mail.
- Show the answer, do not act on it. Use `request` when your app must do something.

---

## 📌 License

[MIT License](LICENSE)

---

**ad-AgentGateway** by [Pythm](https://github.com/Pythm) | [Issues](https://github.com/Pythm/ad-AgentGateway/issues)
