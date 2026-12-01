# muse-backend

Local YouTube Music playback service controlled through a command line or a
newline-delimited JSON protocol. Linux is the primary supported platform.

Install Python 3.10 or later and the system `libmpv` library, then run:

```sh
python -m pip install .
muse-backend setup
muse-backend serve
```

The service runs in the foreground and exits on Ctrl+C or SIGTERM. Existing
configuration, credentials and session data are retained in the previous
`ytm-player` configuration and cache directories.

In another terminal, run `muse-backend --help` to list commands. For example:

```sh
muse-backend play VIDEO_ID
muse-backend pause
muse-backend status
muse-backend request library_albums '{"limit": 25}'
```

On Unix, clients connect to `ytm-player.sock` in `XDG_RUNTIME_DIR`, or to
`ytm.sock` in the configuration directory when `XDG_RUNTIME_DIR` is unset.
Send one UTF-8 JSON object per connection followed by a newline, for example
`{"command":"status","args":{}}`. The response is one JSON object with an
`ok` boolean and either `data` or `error`, followed by a newline. The socket
is restricted to the current user.

Graphical clients can request `events` with `after`, `instance`, and an
optional `timeout` (up to 30 seconds). The response contains the current
`instance` identifier and `revision`. When either differs from the client's
last response, fetch `status` and `queue` again. Send the returned values in
the next `events` request to wait for another change. An omitted instance
returns immediately, and a new instance identifier indicates a server restart.

To build an executable for the current operating system:

```sh
python -m pip install '.[binary]'
python scripts/build_binary.py
```

The executable is written to `dist/muse-backend` (with an `.exe` suffix on
Windows). Linux MPRIS is enabled through the existing configuration.
