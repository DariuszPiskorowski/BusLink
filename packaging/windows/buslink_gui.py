"""PyInstaller entry point with an explicit CI smoke mode."""
import sys

from buslink.gui.app import main

if __name__ == "__main__":
    if sys.argv[1:] == ["--ci-gui-smoke"]:
        from gui_smoke import main as smoke

        sys.exit(smoke([]))
    sys.exit(main())
