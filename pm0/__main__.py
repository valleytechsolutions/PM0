"""Run PM0 under the Cardputer Zero launcher."""

import sys

from .app import App


def main() -> int:
    if not sys.platform.startswith("linux"):
        print("PM0's framebuffer interface runs on Linux.", file=sys.stderr)
        return 1
    from .display import FramebufferDisplay
    from .keys import EvdevInput

    display = None
    keyboard = None
    app = None
    try:
        display = FramebufferDisplay()
        keyboard = EvdevInput()
        app = App()
        display.show(app.render())
        while not app.done:
            changed = app.tick()
            keys = keyboard.poll(0.1)
            for key in keys:
                app.handle(key)
                changed = True
            if changed:
                display.show(app.render())
        return 0
    finally:
        try:
            if app is not None:
                app.close()
        finally:
            try:
                if keyboard is not None:
                    keyboard.close()
            finally:
                if display is not None:
                    display.close()


if __name__ == "__main__":
    raise SystemExit(main())
