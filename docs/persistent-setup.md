# Persistent setup

Use this mode for an SSH login reminder and a systemd user service for Remote Desktop Commander. Installation does **not** start the bridge automatically.

After completing the [requirements](../README.md#requirements), including preparation
of the Python environment, run these commands in your worker account:

```bash
few-chat2agent setup
```

The hook displays the reminder in every eligible interactive Bash SSH session. Start the service and follow its journal:

```bash
systemctl --user start desktop-commander.service
journalctl --user -u desktop-commander.service -f
```

Use the displayed connection details to connect from ChatGPT, then paste the reminder's prompt into the conversation. To display it again:

```bash
few-chat2agent remote-control --show
```

Establish quiescence and stop the bridge before updating the checkout. Run
`uv tool install --editable .` explicitly from the updated checkout, then rerun
`few-chat2agent setup --install-hook` or `few-chat2agent setup --install-service`
for the components you want to refresh. Changes are applied only when needed.

If service installation reports that `daemon-reload` failed, fix the user
manager issue and rerun `few-chat2agent setup --install-service`. The installer records
the pending reload and retries it even when the unit file already matches.
You can inspect the unit with `few-chat2agent setup --preview` without writing files or
reloading the user manager.

See [configuration](../README.md#configuration) and [uninstall](../README.md#uninstall).

## Troubleshooting

Inspect service status and logs:

```bash
systemctl --user status desktop-commander.service
journalctl --user -u desktop-commander.service -n 100
```

Desktop Commander updates automatically before each service start, without
interactive npm prompts. If an update fails, the service can still start
when the local installation remains usable. Check the journal and SSH
reminder for errors.

A running service does not necessarily mean ChatGPT can connect. Check
the connection from ChatGPT and reconnect if needed. If the service fails
repeatedly, resolve the reported error before restarting it.

Wait for active tasks to finish before restarting the service.
