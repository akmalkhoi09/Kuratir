from sortir_foto.config import (
    JPG_EXTENSIONS,
    OUTPUT_FOLDERS,
    RAW_EXTENSIONS,
    SIDECAR_EXTENSIONS,
    default_worker_count,
    get_thresholds,
)


def test_extensions_and_output_folders():
    assert {".cr2", ".cr3", ".nef", ".arw", ".raf", ".orf", ".rw2", ".dng"}.issubset(RAW_EXTENSIONS)
    assert JPG_EXTENSIONS == frozenset({".jpg", ".jpeg"})
    assert SIDECAR_EXTENSIONS == frozenset({".xmp", ".thm", ".aae", ".dop"})
    assert OUTPUT_FOLDERS == ("bagus", "ragu", "kurang")


def test_sensitivity_presets_are_monotonic():
    loose = get_thresholds("Longgar")
    normal = get_thresholds("Normal")
    strict = get_thresholds("Ketat")
    assert loose.blur_kurang < normal.blur_kurang < strict.blur_kurang
    assert loose.blur_ragu < normal.blur_ragu < strict.blur_ragu
    assert loose.shaky_kurang > normal.shaky_kurang > strict.shaky_kurang
    assert loose.dup_burst_hamming < normal.dup_burst_hamming < strict.dup_burst_hamming


def test_default_worker_count_bounded():
    w = default_worker_count()
    assert 2 <= w <= 6
