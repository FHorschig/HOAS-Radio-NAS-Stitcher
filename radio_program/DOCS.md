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

- **Port `8099` (HA Ingress):** Authenticated Web GUI (`Radioprogramm` sidebar panel) and REST API (GZip-compressed API/assets with `Link` preload hints).
- **Port `8000/tcp` (LAN Stream):** Unauthenticated `GET`/`HEAD /stream.mp3` and `GET /health` for Google Nest / Cast receivers. Stays dormant (`0` FFmpeg processes) until a speaker or browser connects.

## Key Features & Reverse Proxy Notes

- **Queue Now:** Queue up to 5 specific songs or podcast episodes from the Programs header or the **Next 30** drawer; manual items play immediately next (preempting live radio) without clearing earlier queued items.
- **Live Radio Stability:** Live streams use a `0.3 s` fast startup buffer with `1.0 s` rebuffer cushion and a `12.0 s` burst buffer (smoothly absorbing network jitter and 4–10 s HLS segments), paired with native Rust PCM crossfading.
- **Reverse Proxy (`stream_url`):** If exposing `/stream.mp3` over HTTPS (for example via Nginx with a wildcard certificate), disable proxy buffering (`proxy_buffering off;`) and compression on `/stream.mp3` so Cast receivers stream smoothly. The add-on already emits `X-Accel-Buffering: no` and bypasses GZip on `/stream.mp3`.

## Optional: 1-Tap Dashboard Button

In addition to the **Cast** button in the add-on header, you can add a Manual Card to your Home Assistant Dashboard (use your configured `stream_url` if set):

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
