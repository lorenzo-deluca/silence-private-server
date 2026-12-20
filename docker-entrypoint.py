"""Entry point of the Docker image: run the server as the unprivileged app user.

Images up to v2026.12.20 ran as root and left root-owned files in the logs/ volume,
which the app user cannot write. Started as root (the default), this hands logs/
to the app user, then drops to it. Started with --user, it changes nothing.
"""

import os
import pwd
import sys

LOGS = "/app/logs"


def main(command: list[str]) -> None:
    if os.getuid() == 0:
        app = pwd.getpwnam("app")
        try:
            for folder, folders, files in os.walk(LOGS):
                for path in [folder, *(os.path.join(folder, name) for name in folders + files)]:
                    os.lchown(path, app.pw_uid, app.pw_gid)
        except OSError as error:
            # Run as root like the older images rather than not at all.
            print(f"Cannot give {LOGS} to the app user ({error}), running as root", flush=True)
        else:
            os.setgroups([])
            os.setgid(app.pw_gid)
            os.setuid(app.pw_uid)
    os.execvp(command[0], command)  # noqa: S606 - the CMD of the Dockerfile, not user input


if __name__ == "__main__":
    main(sys.argv[1:])
