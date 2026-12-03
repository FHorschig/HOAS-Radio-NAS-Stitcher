# HOAS-Radio-NAS-Stitcher (`radio_program`)

Home Assistant OS (HAOS) add-on that stitches local router NAS music (`/media`), live radio streams (direct MP3/AAC, `.m3u`, `.pls`, HLS `.m3u8`), and RSS podcasts into one continuous Cast-compatible MP3 stream (`http://<YOUR-HA-IP>:8000/stream.mp3`), complete with a German-by-default (DE/EN) Web GUI via HA Ingress and Google Cast control.

See [`design.md`](design.md) for the complete architecture, specification, and HAOS installation guide.

## Local Development & Testing

```bash
cd radio_program
mkdir -p dev_data dev_media
pip install -r requirements-dev.txt
DATA_DIR=./dev_data MEDIA_DIR=./dev_media TZ=Europe/Berlin python -m app.main
```

- **Web GUI:** `http://localhost:8099`
- **MP3 Stream:** `http://localhost:8000/stream.mp3`

### Quality & Test Gate

```bash
cd radio_program
ruff format --check . \
  && ruff check . \
  && pylint --max-statements=8 app/ \
  && pylint --max-statements=15 tests/ \
  && mypy app/ \
  && pytest --timeout=1 --disable-socket --allow-unix-socket
```
