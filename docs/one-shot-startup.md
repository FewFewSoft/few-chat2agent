# One-shot startup

Use this mode without installing a systemd user service or reminder hook.

After completing the [requirements](../README.md#requirements), including preparation
of the Python environment, run this from the cloned checkout in your Linux worker:

```bash
few-chat2agent bridge --update
few-chat2agent remote-control --once
```

The command prints **COPY THIS PROMPT INTO CHATGPT** and launches Remote Desktop Commander in the same terminal. Use the displayed connection details to connect from ChatGPT, then paste the prompt into the conversation.

Keep the terminal open while using the bridge. Press **Ctrl-C** to stop it; run the command again to reconnect. There is no automatic restart.

The `bridge --update` command installs or updates Desktop Commander without interactive npm prompts. Run it again when you want to update, with the bridge stopped.

Run only one bridge instance at a time. Stop any existing instance before starting one-shot mode, and do not start
the persistent service while one-shot mode is running.
