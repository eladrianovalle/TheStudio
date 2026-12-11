# Claude Code hooks

There are no hooks left in this directory, and that is the point of the change that emptied it.

## Where `finish-check.py` went

`finish-check.py` was a Stop hook: it holds the first stop of every turn open once, handing the
assistant one paragraph asking it to re-read its own message for work it deferred that nothing is
blocking, then lets the second stop through. It now lives with the rest of Studio's source, as **`studio/finish_check.py`**.
The Studio plugin registers it as a Stop hook in every repository that has the plugin, and a repo
can supply its own paragraph in `.studio/finish-check.txt`.

It moved because a hook kept here reached exactly one machine. The old rule was that nothing kept
here reached a consuming repo, so the hook had to be registered by hand in one person's global
settings; every other machine, Studio installed or not, ran without it. That rule no longer holds
for the finish-check.

## If you had the old hook wired up

**Repoint or remove it now, in the same sitting as pulling this change.** A symlink at
`~/.claude/hooks/finish-check.py`, or any global `hooks.Stop` entry naming that path, is now pointing
at a file that does not exist. A Stop hook that cannot start fails open: it stops running and it
stops *silently*, with nothing to tell you the check is gone. Remove it once the Studio plugin is
installed rather than keeping both: two registrations fire on the same stop and race each other's
marker file.

## What this directory is still for

A hook belongs here only if it is specific to developing Studio itself and should never reach a
consuming repo. Anything worth having in every repo belongs in the shipped set instead, next to
`finish_check.py`.
