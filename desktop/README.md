# Waraqa desktop

An Electron window around `waraqa web`. The installers contain the Python server (built with PyInstaller) and every
model, so nothing else has to be installed or downloaded.

The **Desktop app** workflow builds macOS (one app for Intel and Apple silicon), Windows x64 and Linux x64 installers
for each pull request that touches the app, and tests them by reading a real scan. The Mac app is built and tested on an
Intel Mac; `fuse_arm64.py` adds the Apple silicon half, which is checked but not run. If the Mac job never starts, GitHub
had no free machine for it: re-run the failed jobs. Push a `desktop-v*` tag to publish a release.

Build on your own computer, for its own system only (Python 3.12 and Node 22):

```bash
pip install --prefer-binary ".[web]" "pyinstaller>=6.11,<7"
python desktop/fetch_models.py          # about 240 MB
cd desktop
pyinstaller --noconfirm waraqa-backend.spec --distpath build --workpath build/work
npm ci
npm run dist                            # installers in desktop/dist
```

`npm start` runs the window from the checkout; set `WARAQA_PYTHON` to the Python that has `waraqa[web]`.
