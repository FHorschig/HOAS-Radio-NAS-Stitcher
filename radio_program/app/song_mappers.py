from pathlib import Path

from app import db_song_ratings
from app.models import Source
from app.models_api import VoteResponse
from app.models_songs import SongDetailsResponse, SongTreeEntry
from app.song_probe import SongAudioInfo
from app.vote_bridge import TrackVote


def to_vote_response(
    state: TrackVote, program_id: str | None = None
) -> VoteResponse:
    """Convert TrackVote into API VoteResponse."""
    return VoteResponse(
        program_id=program_id,
        file_path=state.file_path,
        vote=state.vote,
        like_count=state.like_count,
        hotness=state.effective_hotness,
        effective_weight=state.effective_weight,
    )


def to_tree_entry(
    fp: str,
    vote: TrackVote | None,
    stat: db_song_ratings.SongPlayStats | None,
    dur: float | None,
) -> SongTreeEntry:
    """Assemble one SongTreeEntry combining vote, play stats, and duration."""
    st = vote if vote is not None else TrackVote(file_path=fp)
    return SongTreeEntry(
        file_path=fp,
        title=Path(fp).stem or fp,
        vote=st.vote,
        like_count=st.like_count,
        hotness=st.effective_hotness,
        effective_weight=st.effective_weight,
        play_count=stat.play_count if stat is not None else 0,
        last_played_at=stat.last_played_at if stat is not None else None,
        duration_sec=dur,
    )


def compose_song_details(
    source: Source,
    file_pair: tuple[str, int],
    info: SongAudioInfo,
    state_pair: tuple[TrackVote, db_song_ratings.SongPlayStats],
) -> SongDetailsResponse:
    """Build SongDetailsResponse from resolved file, probe, and DB tuples."""
    fp, file_size = file_pair
    vote, play = state_pair
    return SongDetailsResponse(
        source_id=source.id,
        source_name=source.name,
        file_path=fp,
        file_name=Path(fp).name,
        title=info.tags.title or Path(fp).stem or fp,
        artist=info.tags.artist,
        album=info.tags.album,
        year=info.tags.year,
        genre=info.tags.genre,
        format_name=info.format_name,
        bitrate_kbps=info.bitrate_kbps,
        duration_sec=info.duration_sec,
        file_size_bytes=file_size,
        vote=vote.vote,
        like_count=vote.like_count,
        hotness=vote.effective_hotness,
        effective_weight=vote.effective_weight,
        hotness_updated_at=vote.hotness_updated_at,
        play_count=play.play_count,
        last_played_at=play.last_played_at,
    )
