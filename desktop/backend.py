"""Entry point of the server bundled with the desktop app."""

import multiprocessing
import sys

if __name__ == "__main__":
    multiprocessing.freeze_support()  # parallel pages start this program again
    from waraqa.web.app import main

    sys.exit(main())
