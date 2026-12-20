# Radio Program Stitcher (`radio_program`)

Multi-program radio, router NAS music, and RSS podcast stitcher producing one continuous Cast-compatible MP3 stream (`http://<YOUR-HA-IP>:8000/stream.mp3`), complete with a German-by-default (`DE | EN`) Web GUI via Home Assistant Ingress or as an installable standalone PWA behind Nginx + Authelia.

## Prerequisites

1. **Google Cast Integration:** Ensure your Nest Home / Chromecast speakers and Speaker Groups appear under **Settings → Devices & services → Google Cast**.
2. **Router NAS Media Storage (optional):** Go to **Settings → System → Storage → Add network storage**, mount your SMB/NFS music share with usage set to **Media**.
   - *Note:* If you add, rename, or remount Network Storage shares later, **restart this add-on once** so it sees the updated `/media` mount.

## Configuration Options

| Option | Default | Description |
| :--- | :--- | :--- |
| `timezone` | `""` | Optional IANA timezone (e.g. `Europe/Berlin`). Leave blank to use the Home Assistant system timezone. |
| `lan_host` | `""` | Optional LAN IPv4 address advertised to Google Cast speakers (`http://<lan_host>:8000/stream.mp3`). Leave blank to auto-detect via HA Supervisor. |
| `stream_url` | `""` | Optional full `http://` or `https://` stream URL (e.g. `https://radio-stream.homelab.internal/stream.mp3`) advertised to Google Cast speakers and API clients. Overrides `lan_host` when set. |
| `proxy_secret` | *(unset)* | Optional shared secret (`password?`). When set, non-Ingress HTTP requests to port `8099` must carry the matching `X-Radio-Proxy-Secret` header (except `GET /health`). HA Supervisor Ingress (`172.30.32.2`) is always bypassed. |

## Ports & Endpoints

- **Port `8099` (HA Ingress; optional direct host port disabled by default):** Authenticated Web GUI (`Radioprogramm` sidebar panel), PWA manifest/icons/service worker, and REST API (GZip-compressed API/assets with `Link` preload hints). Enable host mapping (`8099/tcp`) under **Configuration → Network** **only** when placing an authenticating reverse proxy (such as Nginx + Authelia) in front of it.
- **Port `8000/tcp` (LAN Stream):** Unauthenticated `GET`/`HEAD /stream.mp3` and `GET /health` for Google Nest / Cast receivers. Never serves `/api/*` or the Web GUI. Stays dormant (`0` FFmpeg processes) until a speaker or browser connects.

## Key Features & Reverse Proxy Notes

- **Queue Now:** Queue up to 5 specific songs or podcast episodes from the Programs header or the **Next 30** drawer; manual items play immediately next (preempting live radio) without clearing earlier queued items.
- **Live Radio Stability:** Live streams use a `0.3 s` fast startup buffer with `1.0 s` rebuffer cushion and a `12.0 s` burst buffer (smoothly absorbing network jitter and 4–10 s HLS segments), paired with native Rust PCM crossfading.
- **Reverse Proxy (`stream_url`):** If exposing `/stream.mp3` over HTTPS (for example via Nginx), disable proxy buffering (`proxy_buffering off;`), request buffering, caching, and compression on `/stream.mp3` so Cast receivers stream smoothly. The add-on already emits `X-Accel-Buffering: no` and bypasses GZip on `/stream.mp3` and `/api/songs/preview`.

---

## Standalone PWA Outside Home Assistant (Nginx + Authelia SSO)

You can use the exact same Web GUI outside the Home Assistant app as an installable PWA at e.g. **`https://radio.homelab.internal`**, protected by Nginx + Authelia SSO, while serving the unauthenticated audio stream at **`https://radio-stream.homelab.internal/stream.mp3`**.

> **Important — Google Cast, HTTPS & `.internal` DNS:**
> - **Certificates:** Browsers on devices that trust your homelab/private CA can install the PWA over HTTPS on `.internal` domains. However, **Google Nest / Chromecast receivers reject self-signed and private-CA certificates** for HTTPS streams. For Cast playback over `https://`, use a publicly trusted certificate (e.g., Let's Encrypt via DNS-01 on a real domain you own with split-horizon local DNS) — otherwise point `stream_url` to plain `http://<YOUR-HA-IP>:8000/stream.mp3` (or `http://radio-stream.homelab.internal/stream.mp3`).
> - **Local DNS on Cast:** Google Cast devices often hardcode `8.8.8.8` / `8.8.4.4`. If your router serves local records for `radio-stream.homelab.internal`, make sure your firewall redirects outbound DNS (port 53) to your local DNS server or blocks Google DNS so Cast resolves the local Nginx IP. If your router enables DNS rebind protection, add an exception for your homelab domain.

### 1. Wire the Add-on in Home Assistant

1. Open **Settings → Add-ons → Radio Program Stitcher → Configuration**.
2. Set:
   - `stream_url`: `https://radio-stream.homelab.internal/stream.mp3` (or your publicly trusted split-DNS stream URL for Cast).
   - `proxy_secret`: Generate a strong random token (e.g., `openssl rand -hex 32`). This prevents other devices on your LAN from bypassing Authelia by hitting `http://<YOUR-HA-IP>:8099` directly.
3. Under **Network**:
   - **External Nginx host** (separate VM/container/server): map container port **`8099/tcp`** to host port **`8099`** (and keep **`8000/tcp`** mapped to **`8000`**).
   - **Nginx running as an HAOS add-on** on the same Docker network: you can leave host port `8099/tcp` disabled and proxy directly to the internal add-on hostname (e.g., `http://<repo-hash>-radio-program:8099`, shown in the add-on's **Info** tab / Supervisor logs, and `:8000` for the stream).
4. Click **Save** and **Restart** the add-on.
5. Verify HA Ingress still works normally in the **Radioprogramm** sidebar panel (HA Supervisor `172.30.32.2` is automatically exempted from `proxy_secret`), while direct LAN access without the header returns `403`:
   ```bash
   curl -i http://<YOUR-HA-IP>:8099/api/status          # 403 Forbidden
   curl -i http://<YOUR-HA-IP>:8099/health              # 200 OK
   ```

### 2. Nginx + Authelia Vhost for the PWA (`radio.homelab.internal`)

This example uses Authelia's modern AuthRequest endpoint (`/api/authz/auth-request`). Adjust `authelia:9091`, TLS certificate paths, `<YOUR-HA-IP>`, and `<PROXY-SECRET>` to match your environment.

```nginx
# /etc/nginx/conf.d/radio-pwa.conf
server {
    listen 80;
    server_name radio.homelab.internal;
    return 301 https://$host$request_uri;
}

server {
    listen 443 ssl;
    http2 on;
    server_name radio.homelab.internal;

    ssl_certificate     /etc/nginx/ssl/fullchain.pem;
    ssl_certificate_key /etc/nginx/ssl/privkey.pem;

    set $upstream_radio    http://<YOUR-HA-IP>:8099;
    set $upstream_authelia http://authelia:9091/api/authz/auth-request;

    # Internal Authelia authorization subrequest
    location /internal/authelia/authz {
        internal;
        proxy_pass $upstream_authelia;
        proxy_pass_request_body off;
        proxy_set_header Content-Length "";
        proxy_set_header Connection "";
        proxy_set_header X-Original-Method $request_method;
        proxy_set_header X-Original-URL $scheme://$http_host$request_uri;
        proxy_set_header X-Forwarded-For $proxy_add_x_forwarded_for;
        proxy_http_version 1.1;
        proxy_cache_bypass $cookie_session;
        proxy_no_cache $cookie_session;
    }

    # Live browser preview stream & song previews (no buffering / no gzip)
    location ~ ^/(stream\.mp3|api/songs/preview)$ {
        auth_request /internal/authelia/authz;
        auth_request_set $redirection_url $upstream_http_location;
        error_page 401 =302 $redirection_url;

        proxy_pass $upstream_radio;
        proxy_http_version 1.1;
        proxy_set_header Host $host;
        proxy_set_header X-Forwarded-Proto $scheme;
        proxy_set_header X-Forwarded-Host $host;
        proxy_set_header X-Forwarded-For $proxy_add_x_forwarded_for;
        proxy_set_header X-Radio-Proxy-Secret "<PROXY-SECRET>";

        proxy_buffering off;
        proxy_request_buffering off;
        proxy_cache off;
        gzip off;
        proxy_read_timeout 86400s;
        proxy_send_timeout 86400s;
    }

    # Web UI, PWA assets, and REST API
    location / {
        auth_request /internal/authelia/authz;
        auth_request_set $user $upstream_http_remote_user;
        auth_request_set $groups $upstream_http_remote_groups;
        auth_request_set $redirection_url $upstream_http_location;
        error_page 401 =302 $redirection_url;

        proxy_pass $upstream_radio;
        proxy_http_version 1.1;
        proxy_set_header Host $host;
        proxy_set_header X-Forwarded-Proto $scheme;
        proxy_set_header X-Forwarded-Host $host;
        proxy_set_header X-Forwarded-For $proxy_add_x_forwarded_for;
        proxy_set_header Remote-User $user;
        proxy_set_header Remote-Groups $groups;
        proxy_set_header X-Radio-Proxy-Secret "<PROXY-SECRET>";
    }
}
```

> **Note on PWA Manifest & Icons with Authelia:**
> `index.html` links `./manifest.webmanifest` with `crossorigin="use-credentials"` so browsers send Authelia session cookies when fetching the manifest. Some clients (such as iOS Home Screen icon fetchers or desktop launchers) occasionally fetch icons/manifests without cookies. If your launcher shows a blank icon, you can add a narrow Authelia `bypass` rule only for static PWA metadata:
> ```yaml
> access_control:
>   rules:
>     - domain: radio.homelab.internal
>       resources:
>         - "^/manifest\\.webmanifest$"
>         - "^/(icon-192|icon-512|icon-maskable-512|apple-touch-icon|logo)\\.png$"
>         - "^/sw\\.js$"
>       policy: bypass
>     - domain: radio.homelab.internal
>       policy: one_factor # or two_factor
> ```
> Never add `bypass` rules for `/`, `/api/*`, or `/stream.mp3` on the authenticated PWA host.

### 3. Nginx Vhost for the Cast Stream (`radio-stream.homelab.internal`)

Google Nest / Cast speakers cannot complete Authelia SSO logins. Expose **only** port `8000` (which physically cannot serve `/api/*` or the GUI) on the dedicated stream hostname **without** Authelia:

```nginx
# /etc/nginx/conf.d/radio-stream.conf
server {
    listen 80;
    server_name radio-stream.homelab.internal;
    # Keep plain HTTP working if Cast falls back from HTTPS, or redirect if
    # using a publicly trusted CA certificate:
    location / {
        proxy_pass http://<YOUR-HA-IP>:8000;
        proxy_http_version 1.1;
        proxy_set_header Host $host;
        proxy_set_header X-Forwarded-Proto $scheme;
        proxy_set_header X-Forwarded-For $proxy_add_x_forwarded_for;
        proxy_buffering off;
        proxy_request_buffering off;
        proxy_cache off;
        gzip off;
        proxy_read_timeout 86400s;
        proxy_send_timeout 86400s;
    }
}

server {
    listen 443 ssl;
    http2 on;
    server_name radio-stream.homelab.internal;

    ssl_certificate     /etc/nginx/ssl/fullchain.pem;
    ssl_certificate_key /etc/nginx/ssl/privkey.pem;

    location / {
        proxy_pass http://<YOUR-HA-IP>:8000;
        proxy_http_version 1.1;
        proxy_set_header Host $host;
        proxy_set_header X-Forwarded-Proto $scheme;
        proxy_set_header X-Forwarded-For $proxy_add_x_forwarded_for;
        proxy_buffering off;
        proxy_request_buffering off;
        proxy_cache off;
        gzip off;
        proxy_read_timeout 86400s;
        proxy_send_timeout 86400s;
    }
}
```

### 4. Installing the PWA

Open `https://radio.homelab.internal`, sign in via Authelia, and install:
- **Android (Chrome / Edge):** Menu **⋮** → **Install app** / **Add to Home screen** (generates a standalone launcher app with the maskable icon and notch safe-area spacing).
- **iOS / iPadOS (Safari):** **Share** → **Add to Home Screen**.
- **Desktop (Chrome / Edge):** Click the **Install** icon in the address bar.

When an Authelia session expires later, API fetches (`redirect: "manual"`) detect the redirect/`401` and automatically reload cleanly to the Authelia login screen (or show a toast without discarding edits if you have unsaved changes). The minimal service worker (`./sw.js`) has no `fetch` listener and is skipped automatically under `/api/hassio_ingress/` paths.

---

## Starting the Stream in a Home Assistant Routine / Automation

Because `/stream.mp3` wakes on demand and automatically returns to dormant (`0` FFmpeg processes) when playback stops, Home Assistant routines simply call `media_player.play_media` pointing at your stream URL (`https://radio-stream.homelab.internal/stream.mp3` or `http://<YOUR-HA-IP>:8000/stream.mp3`).

### 1. Automation Example (Morning Radio Routine)

Add this under **Settings → Automations & scenes → Create automation → Edit in YAML** (or in `automations.yaml`):

```yaml
alias: "Morning Radio Routine"
description: "Start Radioprogramm on the Kitchen Nest every weekday at 07:00"
triggers:
  - trigger: time
    at: "07:00:00"
conditions:
  - condition: time
    weekday:
      - mon
      - tue
      - wed
      - thu
      - fri
actions:
  - action: media_player.volume_set
    target:
      entity_id: media_player.your_nest_or_speaker_group
    data:
      volume_level: 0.35
  - action: media_player.play_media
    target:
      entity_id: media_player.your_nest_or_speaker_group
    data:
      media_content_id: "https://radio-stream.homelab.internal/stream.mp3"
      media_content_type: "audio/mpeg"
      extra:
        title: "Radioprogramm"
        stream_type: "LIVE"
mode: single
```

### 2. Reusable Home Assistant Scripts (Automations, Dashboards, Assist / Voice)

Define reusable scripts in `scripts.yaml` (or via **Settings → Automations & scenes → Scripts**) so you can trigger start/stop from routines, NFC tags, or voice commands:

```yaml
start_radioprogramm:
  alias: "Radioprogramm starten"
  icon: mdi:radio
  sequence:
    - action: media_player.play_media
      target:
        entity_id: media_player.your_nest_or_speaker_group
      data:
        media_content_id: "https://radio-stream.homelab.internal/stream.mp3"
        media_content_type: "audio/mpeg"
        extra:
          title: "Radioprogramm"
          stream_type: "LIVE"

stop_radioprogramm:
  alias: "Radioprogramm stoppen"
  icon: mdi:stop
  sequence:
    - action: media_player.media_stop
      target:
        entity_id: media_player.your_nest_or_speaker_group
```

### 3. Optional: 1-Tap Dashboard Button

In addition to the **Cast** button in the web header, you can add a Manual Card to your Home Assistant Dashboard:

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
    media_content_id: "https://radio-stream.homelab.internal/stream.mp3"
    media_content_type: "audio/mpeg"
    extra:
      title: "Radioprogramm"
      stream_type: "LIVE"
```

*(If you are not using a publicly trusted HTTPS reverse proxy for Cast, replace the URL above with `http://<YOUR-HA-IP>:8000/stream.mp3`.)*

### 4. Optional: Switching Programs or Pre-Warming via `rest_command`

If a routine should switch to a specific program (e.g., `morning_jazz`) or trigger pre-warmed casting via the add-on's API before playing, add `rest_command` entries in `configuration.yaml` (storing the shared secret in `secrets.yaml` as `radio_proxy_secret`):

```yaml
rest_command:
  radio_activate_program:
    url: "http://<YOUR-HA-IP>:8099/api/programs/{{ program_id }}/activate"
    method: POST
    headers:
      X-Radio-Proxy-Secret: !secret radio_proxy_secret
  radio_cast_play:
    url: "http://<YOUR-HA-IP>:8099/api/cast/play"
    method: POST
    content_type: "application/json"
    headers:
      X-Radio-Proxy-Secret: !secret radio_proxy_secret
    payload: '{"device_id": "{{ entity_id }}"}'
```

Then in a routine, call `rest_command.radio_activate_program` (`data: { program_id: "standardprogramm" }`) followed by `rest_command.radio_cast_play` (`data: { entity_id: "media_player.your_nest_or_speaker_group" }`) or `media_player.play_media`. *(Note: omit the `headers:` block if `proxy_secret` is unset.)*
