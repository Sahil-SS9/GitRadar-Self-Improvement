# GitRadar Studio for Hermes Desktop

A **GitRadar** row in the Hermes Desktop sidebar that opens **GitRadar Studio**: today's GitHub finds,
your marks, your ideas and their idea checks, and your repo library, on one page.

This add-on is only the Desktop half. The Studio itself is served on your own machine by
[GitRadar](https://github.com/Sahil-SS9/GitRadar-Self-Improvement), a personal research radar for
developers (Python standard library only), so set GitRadar up first.

## Install

1. Set up GitRadar and run it once (see the [quick start](https://github.com/Sahil-SS9/GitRadar-Self-Improvement#quick-start)).
2. Start the Studio and leave it running:

   ```bash
   python3 scripts/gitradar-studio.py serve --settings config/settings.json
   ```

3. Install this add-on, then restart Hermes Desktop:

   ```bash
   hermes plugins install gitradar-studio
   ```

A **GitRadar** row appears in the sidebar. If the Studio is not running, the page says so and shows
the command that starts it, with a button to try again.

## What it touches

- **Network:** only the Studio on this machine. It checks `http://127.0.0.1:8823/api/health`, then shows the
  Studio in the SDK's `SandboxedFrame` (scripts and forms only, an opaque origin: the Studio cannot reach
  the app, its storage or the preload bridge, and cannot open windows or navigate the app). The address is
  loopback only: a stored address that is not plain `http` on `127.0.0.1` or `localhost` is ignored, so the
  frame cannot be pointed at another machine.
- **Links:** when you click a link in the Studio that would open a new tab (a repo on GitHub, say), the
  Studio asks this add-on to open it, and it opens it in your browser through `ctx.os.openExternal`. Only
  `http`/`https` addresses are opened, and only when the request comes from the Studio's own frame.
- **Storage:** one optional key in the plugin's own storage (`ctx.storage`), `studioUrl`, for a Studio on
  another local port. The add-on never writes it.
- **No agent capabilities:** no tools, hooks, middleware, environment variables, shell commands,
  background work or telemetry, and it never updates itself.
- **The Studio itself** (outside this add-on) reads and writes GitRadar's own files on your machine and
  answers only on 127.0.0.1, with a per-page token for every private read and every change. What GitRadar
  sends to GitHub and other services is described in its [architecture guide](https://github.com/Sahil-SS9/GitRadar-Self-Improvement/blob/master/docs/architecture.md#what-leaves-the-machine).

## Licence

MIT, as GitRadar.
