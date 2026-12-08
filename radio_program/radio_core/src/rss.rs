use chrono::{DateTime, FixedOffset, NaiveDateTime, TimeZone, Utc};
use chrono_tz::Tz;
use quick_xml::events::Event;
use quick_xml::Reader;

use crate::error::CoreError;
use crate::models::EpisodeInfo;

#[uniffi::export]
pub fn parse_itunes_duration(raw: Option<String>) -> Option<f64> {
    let text = raw?;
    let trimmed = text.trim();
    if trimmed.is_empty() {
        return None;
    }
    let nums: Option<Vec<f64>> = trimmed
        .split(':')
        .map(|part| part.trim().parse::<f64>().ok())
        .collect();
    let nums = nums?;
    let total = match nums.as_slice() {
        [ss] => *ss,
        [mm, ss] => mm * 60.0 + ss,
        [hh, mm, ss] => hh * 3600.0 + mm * 60.0 + ss,
        _ => return None,
    };
    if total > 0.0 && total.is_finite() {
        Some(total)
    } else {
        None
    }
}

fn parse_rfc2822_or_naive(raw: &str) -> Option<DateTime<FixedOffset>> {
    if let Ok(dt) = DateTime::parse_from_rfc2822(raw) {
        return Some(dt);
    }
    if let Ok(dt) = DateTime::parse_from_rfc3339(raw) {
        return Some(dt);
    }
    // Handle naive RFC-2822 strings without timezone (treat as UTC per design.md)
    for fmt in [
        "%a, %d %b %Y %H:%M:%S",
        "%d %b %Y %H:%M:%S",
        "%a, %d %b %Y %H:%M",
        "%Y-%m-%d %H:%M:%S",
    ] {
        if let Ok(naive) = NaiveDateTime::parse_from_str(raw, fmt) {
            return Some(Utc.from_utc_datetime(&naive).fixed_offset());
        }
    }
    // Some feeds use GMT / UT / Z or odd spaces; retry appending +0000
    let with_utc = format!("{raw} +0000");
    DateTime::parse_from_rfc2822(&with_utc).ok()
}

#[uniffi::export]
pub fn parse_pub_date(raw: Option<String>, tz_name: String) -> Option<String> {
    let text = raw?;
    let trimmed = text.trim();
    if trimmed.is_empty() {
        return None;
    }
    let parsed = parse_rfc2822_or_naive(trimmed)?;
    if let Ok(tz) = tz_name.parse::<Tz>() {
        Some(parsed.with_timezone(&tz).to_rfc3339())
    } else {
        Some(parsed.to_rfc3339())
    }
}

#[derive(Default)]
struct ItemBuilder {
    guid: Option<String>,
    title: Option<String>,
    enclosure_url: Option<String>,
    pub_date: Option<String>,
    duration: Option<String>,
}

impl ItemBuilder {
    fn build(self, tz_name: &str) -> Option<EpisodeInfo> {
        let url = self.enclosure_url?.trim().to_string();
        if !url.starts_with("http://") && !url.starts_with("https://") {
            return None;
        }
        let guid = self
            .guid
            .map(|s| s.trim().to_string())
            .filter(|s| !s.is_empty())
            .unwrap_or_else(|| url.clone());
        let title = self
            .title
            .map(|s| s.trim().to_string())
            .filter(|s| !s.is_empty())
            .unwrap_or_else(|| guid.clone());
        let published_at = parse_pub_date(self.pub_date, tz_name.to_string());
        let duration_sec = parse_itunes_duration(self.duration);
        Some(EpisodeInfo {
            guid,
            title,
            url,
            published_at,
            duration_sec,
        })
    }
}

fn extract_enclosure_url(
    e: &quick_xml::events::BytesStart<'_>,
) -> Option<String> {
    for attr in e.attributes().flatten() {
        if attr.key.as_ref() == b"url" {
            if let Ok(val) = attr.unescape_value() {
                return Some(val.into_owned());
            }
        }
    }
    None
}

fn tag_local_name(raw: &[u8]) -> String {
    let s = String::from_utf8_lossy(raw);
    s.rsplit(':').next().unwrap_or(&s).to_ascii_lowercase()
}

fn is_itunes_duration_tag(raw: &[u8]) -> bool {
    let s = String::from_utf8_lossy(raw).to_ascii_lowercase();
    s == "itunes:duration" || s.ends_with("}duration")
}

#[uniffi::export]
pub fn parse_rss_xml(
    xml_text: String,
    tz_name: String,
) -> Result<Vec<EpisodeInfo>, CoreError> {
    let mut reader = Reader::from_str(&xml_text);
    reader.config_mut().trim_text(false);
    let mut buf = Vec::new();
    let mut episodes = Vec::new();
    let mut in_item = false;
    let mut current = ItemBuilder::default();
    let mut active_field: Option<&'static str> = None;
    let mut text_acc = String::new();

    loop {
        match reader.read_event_into(&mut buf) {
            Ok(Event::Start(ref e)) => {
                let name = e.name();
                let raw = name.as_ref();
                let local = tag_local_name(raw);
                if local == "item" {
                    in_item = true;
                    current = ItemBuilder::default();
                    active_field = None;
                } else if in_item {
                    if local == "enclosure" {
                        if let Some(u) = extract_enclosure_url(e) {
                            current.enclosure_url = Some(u);
                        }
                    } else {
                        active_field = match local.as_str() {
                            "guid" => Some("guid"),
                            "title" => Some("title"),
                            "pubdate" => Some("pubdate"),
                            "duration" if is_itunes_duration_tag(raw) => {
                                Some("duration")
                            }
                            _ => None,
                        };
                        text_acc.clear();
                    }
                }
            }
            Ok(Event::Empty(ref e)) => {
                if in_item && tag_local_name(e.name().as_ref()) == "enclosure" {
                    if let Some(u) = extract_enclosure_url(e) {
                        current.enclosure_url = Some(u);
                    }
                }
            }
            Ok(Event::Text(e)) => {
                if in_item && active_field.is_some() {
                    if let Ok(t) = e.unescape() {
                        text_acc.push_str(&t);
                    }
                }
            }
            Ok(Event::CData(e)) => {
                if in_item && active_field.is_some() {
                    text_acc.push_str(&String::from_utf8_lossy(e.as_ref()));
                }
            }
            Ok(Event::End(ref e)) => {
                let local = tag_local_name(e.name().as_ref());
                if local == "item" && in_item {
                    in_item = false;
                    active_field = None;
                    if let Some(ep) = std::mem::take(&mut current).build(&tz_name)
                    {
                        episodes.push(ep);
                    }
                } else if in_item {
                    if let Some(field) = active_field.take() {
                        let val = std::mem::take(&mut text_acc);
                        match field {
                            "guid" => current.guid = Some(val),
                            "title" => current.title = Some(val),
                            "pubdate" => current.pub_date = Some(val),
                            "duration" => current.duration = Some(val),
                            _ => {}
                        }
                    }
                }
            }
            Ok(Event::Eof) => break,
            Err(err) => {
                return Err(CoreError::RssParse {
                    detail: err.to_string(),
                });
            }
            _ => {}
        }
        buf.clear();
    }
    Ok(episodes)
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn parses_durations_and_naive_pubdate_in_berlin() {
        assert_eq!(parse_itunes_duration(Some("45".into())), Some(45.0));
        assert_eq!(parse_itunes_duration(Some("12:30".into())), Some(750.0));
        assert_eq!(
            parse_itunes_duration(Some("01:01:05".into())),
            Some(3665.0)
        );
        assert_eq!(parse_itunes_duration(Some("bad".into())), None);
        let iso = parse_pub_date(
            Some("Mon, 02 Mar 2026 05:30:00".into()),
            "Europe/Berlin".into(),
        )
        .unwrap();
        assert!(iso.starts_with("2026-03-02T06:30:00+01:00"));
    }

    #[test]
    fn parses_rss_items() {
        let xml = r#"<?xml version="1.0" encoding="UTF-8"?>
<rss version="2.0" xmlns:itunes="http://www.itunes.com/dtds/podcast-1.0.dtd">
  <channel>
    <item>
      <guid>ep-today</guid>
      <title>Morning &amp; News</title>
      <pubDate>Mon, 02 Mar 2026 05:30:00</pubDate>
      <itunes:duration>12:30</itunes:duration>
      <enclosure url="https://cdn.example.com/ep1.mp3" type="audio/mpeg" />
    </item>
  </channel>
</rss>"#;
        let eps = parse_rss_xml(xml.into(), "Europe/Berlin".into()).unwrap();
        assert_eq!(eps.len(), 1);
        assert_eq!(eps[0].guid, "ep-today");
        assert_eq!(eps[0].title, "Morning & News");
        assert_eq!(eps[0].duration_sec, Some(750.0));
    }
}
