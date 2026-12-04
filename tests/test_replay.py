from scripts.replay import CHUNK_BYTES, frames


def test_frames_are_40ms_with_channel_byte():
    assert CHUNK_BYTES == 1280  # 40 ms of 16 kHz 16-bit mono
    pcm = bytes(range(256)) * 11  # 2816 bytes = 2 full chunks + 256-byte tail
    out = list(frames(pcm, channel=1))
    assert [len(f) for f in out] == [1281, 1281, 257]
    assert all(f[0] == 1 for f in out)
    assert b"".join(f[1:] for f in out) == pcm
