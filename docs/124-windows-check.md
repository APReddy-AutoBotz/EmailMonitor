# 124 — Windows check and one-command demo

**Status:** built 2026-12-23.

The owner will download the finished project onto a Windows computer. Until now nothing had run on Windows. GitHub offers Windows computers for automatic checks, so this no longer needs the owner's.

## What changed

* **`scripts/demo.py`** starts the demo server and the screens with one command and stops both with Ctrl+C. The first start also installs the screens, with the exact pnpm version the project names. Before, it took two terminals and a separate installation. It listens on this computer only and says what is missing instead of failing with a long error.
* **`.gitattributes`** keeps every file exactly as committed. Git for Windows changes line endings by default. Shell scripts would then fail inside the Linux containers of the full app, and files checked by their digest would no longer match.
* **The `windows-demo` check** runs on Windows with that Git default switched on: files unchanged, the installation steps of [document 115](115-run-on-your-own-computer.md), the demo (page, sign-in, sample contacts) and the setup command's tests.

A copy cloned on Windows before this change keeps its altered files. Clone it again.

## What it doesn't show

* The full app on Windows. GitHub's Windows computers can't run its Linux containers, so that stays a test on a real computer with Docker Desktop.
* The screens in a browser on Windows. The check asks for the same addresses as a browser would, but clicks nothing. Browser tests run on Linux.

## What the first run found

The installation steps of document 115 had stopped working, on every system. `corepack` took the newest pnpm (12) when started from the project folder, and the project accepts only version 11.25.0. On Windows, `corepack enable` can also need administrator rights. The demo command no longer uses it.
