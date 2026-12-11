# Radio Program Stitcher (`radio_program`)

Multi-program radio, router NAS music, and RSS podcast stitcher producing one continuous Cast-compatible MP3 stream (`http://<YOUR-HA-IP>:8000/stream.mp3`), complete with a German-by-default (`DE | EN`) Web GUI via Home Assistant Ingress.

## Prerequisites

1. **Google Cast Integration:** Ensure your Nest Home / Chromecast speakers and Speaker Groups appear under **Settings → Devices & services → Google Cast**.
2. **Router NAS Media Storage (optional):** Go to **Settings → System → Storage → Add network storage**, mount your SMB/NFS music share with usage set to **Media**.
   - *Note:* If you add, rename, or remount Network Storage shares later, **restart this add-on once** so it sees the updated `/media` mount.

## Configuration Options

| Option | Default | Description |
| :--- | :--- | :--- |
| `timezone` | `""` | Optional IANA timezone (e.g. `Europe/Berlin`). Leave blank to use the Home Assistant system timezone. |
| `lan_host` | `""` | Optional LAN IPv4 address advertised to Google Cast speakers (`http://<lan_host>:8000/stream.mp3`). Leave blank to auto-detect via HA Supervisor. |
| `stream_url` | `""` | Optional full `http://` or `https://` stream URL (e.g. `https://stream.homelab.com/stream.mp3`) advertised to Google Cast speakers and API clients. Overrides `lan_host` when set. |

## Ports & Endpoints

- **Port `8099` (HA Ingress):** Authenticated Web GUI (`Radioprogramm` sidebar panel) and REST API.
- **Port `8000/tcp` (LAN Stream):** Unauthenticated `GET`/`HEAD /stream.mp3` and `GET /health` for Google Nest / Cast receivers. Stays dormant (`0` FFmpeg processes) until a speaker or browser connects.

## Optional: 1-Tap Dashboard Button

In addition to the **Cast** button in the add-on header, you can add a Manual Card to your Home Assistant Dashboard:

```yaml
type: button
name: Radioprogramm starten
icon: mdi:radio
tap_action:
  action: perform-action
  perform_action: media_player.play_media
  target:
    entity_id: media_player.your_nest_or_speaker_group
  data:
    media_content_id: "http://<YOUR-HA-IP>:8000/stream.mp3"
    media_content_type: "audio/mpeg"
    extra:
      title: "Radioprogramm"
      stream_type: "LIVE"
```
