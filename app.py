"""Adatech AI Gen. Run:  python app.py   (--browser to use your web browser, --port 8790)"""
import argparse
import io
import os
import signal
import sys
import threading
import webbrowser

for _n in ("stdout", "stderr"):             # a windowed .exe has no console to write to
    if getattr(sys, _n) is None:
        setattr(sys, _n, io.StringIO())

from studio import APP_NAME, __version__, config, media, server, services, update      # noqa: E402


def already_open():
    """One copy at a time: two queues would fight over the graphics card."""
    f = config.data_dir() / "running.json"
    try:
        import json
        url = json.loads(f.read_text(encoding="utf-8"))["url"]
        config.http(url + "api/state", {}, {"X-Studio": "1"}, timeout=3)
        return url
    except (OSError, ValueError, KeyError, config.StudioError):
        return None


def install(url, license_ok):
    try:
        config.http(url + "api/install_all", {"license": license_ok}, {"X-Studio": "1"}, timeout=120)
    except config.StudioError as e:
        print("Setup:", e, flush=True)


def main():
    ap = argparse.ArgumentParser(description=APP_NAME)
    ap.add_argument("--browser", action="store_true", help="open in the web browser instead of a window")
    ap.add_argument("--no-open", action="store_true", help="only run the server")
    ap.add_argument("--server", action="store_true", help="no window: phones and other computers use the app over the network, with a key")
    ap.add_argument("--allow-internet", action="store_true", help="with --server: also accept addresses outside your own network. Put it behind HTTPS")
    ap.add_argument("--new-key", action="store_true", help="make a new key; devices must sign in again")
    ap.add_argument("--port", type=int, default=8790)
    ap.add_argument("--install", action="store_true", help="install every engine that suits this computer")
    ap.add_argument("--accept-model-license", action="store_true", help="you have read and accept the MiniMax H3 and NVIDIA CUDA licences")
    ap.add_argument("--version", action="version", version=__version__)
    a = ap.parse_args()
    url = already_open()
    if url:
        print("Already running at", url)
        if a.install:
            install(url, a.accept_model_license)
        if not a.no_open and not config.http(url + "api/focus", {}, {"X-Studio": "1"}, timeout=10).get("window"):
            webbrowser.open(url)
        return
    a.no_open |= a.server
    server.ANYWHERE = a.allow_internet
    signal.signal(signal.SIGTERM, lambda *_: sys.exit(0))       # a server being stopped: close the engines too
    services.sweep()
    update.tidy()
    update.watch()
    media.get_tools(lambda t: print(t, flush=True))
    srv, url = server.start(a.port)
    if a.server or a.new_key:
        server.share(True, a.new_key)
        v = server.share_info()
        print("Open one of these on a phone or another computer: " + "  ".join(v["urls"]) + f"\nKey: {v['key']}", flush=True)
    config.write_json(config.data_dir() / "running.json", {"url": url, "pid": os.getpid()})
    print(f"{APP_NAME} {__version__} is running at {url}", flush=True)
    if a.install:
        threading.Thread(target=install, args=(url, a.accept_model_license), daemon=True).start()
        url += "#setup"
    try:
        if not a.browser and not a.no_open:
            try:
                import webview
                server.WINDOW = webview.create_window(APP_NAME, url, width=1360, height=900, min_size=(980, 680), background_color="#0c0e15")
                webview.settings["ALLOW_DOWNLOADS"] = True
                webview.start(private_mode=False, storage_path=str(config.data_dir() / "window"))
                return
            except Exception as e:      # noqa: BLE001 - no WebView2 on this PC: the browser works just as well
                print("Using the web browser:", e)
        if not a.no_open:
            webbrowser.open(url)
        while not server.QUIT.wait(1):
            pass
    except KeyboardInterrupt:
        pass
    finally:
        server.stop(srv)
        (config.data_dir() / "running.json").unlink(missing_ok=True)
        update.finish()


if __name__ == "__main__":
    main()
