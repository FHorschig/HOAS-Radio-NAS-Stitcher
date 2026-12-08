#[uniffi::export]
pub fn parse_pls_text(text: String) -> Option<String> {
    for raw_line in text.lines() {
        let line = raw_line.trim();
        let Some((lhs, rhs)) = line.split_once('=') else {
            continue;
        };
        let lower_lhs = lhs.to_ascii_lowercase();
        let Some(digits) = lower_lhs.strip_prefix("file") else {
            continue;
        };
        if !digits.is_empty() && digits.bytes().all(|b| b.is_ascii_digit()) {
            let url = rhs.trim();
            if url.starts_with("http://") || url.starts_with("https://") {
                return Some(url.to_string());
            }
        }
    }
    None
}

#[uniffi::export]
pub fn parse_m3u_text(text: String, original_url: String) -> Option<String> {
    let cleaned = text.trim_start_matches('\u{feff}');
    if cleaned.contains("#EXT-X-") {
        return Some(original_url);
    }
    for raw_line in cleaned.lines() {
        let line = raw_line.trim();
        if !line.is_empty()
            && !line.starts_with('#')
            && (line.starts_with("http://") || line.starts_with("https://"))
        {
            return Some(line.to_string());
        }
    }
    None
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn parses_pls_and_m3u_and_preserves_hls() {
        assert_eq!(
            parse_pls_text("[playlist]\nFile1=https://x/s.mp3".into()),
            Some("https://x/s.mp3".into())
        );
        assert_eq!(
            parse_m3u_text(
                "#EXTM3U\n#EXT-X-VERSION:3\n".into(),
                "https://r/hls.m3u".into()
            ),
            Some("https://r/hls.m3u".into())
        );
        assert_eq!(
            parse_m3u_text(
                "\u{feff}# comment\nhttps://br.de/a.mp3\n".into(),
                "https://r/br.m3u".into()
            ),
            Some("https://br.de/a.mp3".into())
        );
    }
}
