from __future__ import annotations

from collections import defaultdict

from sortir_foto.analyzer import hamming_distance
from sortir_foto.config import (
    AnalysisResult,
    Category,
    ClassificationResult,
    SortConfig,
    Thresholds,
    get_thresholds,
)

_RANK: dict[Category, int] = {"bagus": 0, "ragu": 1, "kurang": 2}


def _worse(a: Category, b: Category) -> Category:
    return a if _RANK[a] >= _RANK[b] else b


def _composite_quality(res: AnalysisResult) -> float:
    score = min(res.blur_score, 800.0) - 400.0 * res.shaky_score
    if res.face.count > 0:
        score += 0.5 * min(res.face.primary_sharpness, 600.0)
        score -= 0.6 * abs(res.face.primary_brightness - 128.0)
        score -= 220.0 * res.face.eye_blink_score
    return float(score)


def _evaluate_single(
    res: AnalysisResult,
    config: SortConfig,
    th: Thresholds,
) -> tuple[Category, list[str]]:
    if res.load_error:
        return "ragu", ["gagal baca / korup"]

    cat: Category = "bagus"
    reasons: list[str] = []

    if config.check_blur and not (config.check_face and res.face.count > 0):
        if res.blur_score < th.blur_kurang:
            cat = _worse(cat, "kurang")
            reasons.append("blur parah")
        elif res.blur_score < th.blur_ragu:
            cat = _worse(cat, "ragu")
            reasons.append("agak blur")

    if config.check_shaky:
        if res.shaky_score >= th.shaky_kurang:
            cat = _worse(cat, "kurang")
            reasons.append("shaky / goyang")
        elif res.shaky_score >= th.shaky_ragu:
            cat = _worse(cat, "ragu")
            reasons.append("agak shaky")

    if config.require_face and res.face.count == 0:
        cat = _worse(cat, "kurang")
        reasons.append("wajah tidak terlihat")

    if config.check_face and res.face.count > 0:
        f = res.face
        primary_severe = (
            f.primary_sharpness < th.face_sharp_kurang
            or f.primary_brightness < th.face_dark_kurang
            or f.primary_brightness > th.face_bright_kurang
            or f.primary_contrast < th.face_contrast_kurang
        )
        primary_borderline = (
            f.primary_sharpness < th.face_sharp_ragu
            or f.primary_brightness < th.face_dark_ragu
            or f.primary_brightness > th.face_bright_ragu
            or f.primary_contrast < th.face_contrast_ragu
            or f.primary_confidence < th.face_conf_ragu
        )

        primary_turned_severe = (
            f.pose_angle >= th.face_pose_kurang
            or f.yaw_5pt >= th.face_yaw5_kurang
        )
        primary_turned_borderline = f.pose_angle >= th.face_pose_ragu

        if primary_severe:
            cat = _worse(cat, "kurang")
            reasons.append("wajah tidak jelas")
        elif primary_turned_severe:
            cat = _worse(cat, "kurang")
            reasons.append("wajah menoleh / tidak menghadap kamera")
        elif primary_borderline:
            cat = _worse(cat, "ragu")
            reasons.append("wajah kurang jelas")
        elif primary_turned_borderline:
            cat = _worse(cat, "ragu")
            reasons.append("wajah agak menoleh")
        elif f.count >= 2:
            # Primary face passed cleanly; only clearly blurry/dark co-subject triggers 'ragu'
            # so natural f/2.8 stage depth-of-field on adjacent members doesn't demote sharp center shots.
            cosubject_issue = (
                f.worst_cosubject_sharpness < th.face_sharp_kurang
                or f.worst_cosubject_brightness < th.face_dark_kurang
                or f.worst_cosubject_brightness > th.face_bright_kurang
                or f.worst_cosubject_contrast < th.face_contrast_kurang
            )
            if cosubject_issue:
                cat = _worse(cat, "ragu")
                reasons.append("wajah pendamping kurang jelas")

    if config.check_closed_eyes and res.face.count > 0:
        blink = res.face.eye_blink_score
        if blink >= th.eye_blink_kurang:
            cat = _worse(cat, "kurang")
            reasons.append("mata merem")
        elif blink >= th.eye_blink_ragu:
            cat = _worse(cat, "ragu")
            reasons.append("mata merem / berkedip")

    if not reasons:
        reasons.append("tajam")

    return cat, reasons


class _UnionFind:
    def __init__(self, n: int) -> None:
        self.parent = list(range(n))

    def find(self, x: int) -> int:
        while self.parent[x] != x:
            self.parent[x] = self.parent[self.parent[x]]
            x = self.parent[x]
        return x

    def union(self, a: int, b: int) -> None:
        ra, rb = self.find(a), self.find(b)
        if ra != rb:
            self.parent[rb] = ra


def _hash_bands(h: int) -> tuple[int, ...]:
    # 6 disjoint bands covering 64 bits guarantees >=1 exact band match for Hamming <= 5.
    return (
        (h >> 0) & 0x7FF,
        (h >> 11) & 0x7FF,
        (h >> 22) & 0x7FF,
        (h >> 33) & 0x7FF,
        (h >> 44) & 0x3FF,
        (h >> 54) & 0x3FF,
    )


def _cluster_duplicates(
    results: list[AnalysisResult],
    th: Thresholds,
) -> dict[int, list[int]]:
    n = len(results)
    uf = _UnionFind(n)

    valid_indices = [i for i, r in enumerate(results) if r.load_error is None]
    if len(valid_indices) < 2:
        return {}

    # 1. Burst window clustering (time-sorted sliding window + 256-bit center pose check)
    by_time = sorted(valid_indices, key=lambda idx: (results[idx].timestamp, results[idx].unit.unit_id))
    for pos, i in enumerate(by_time):
        ri = results[i]
        for j_pos in range(pos + 1, len(by_time)):
            j = by_time[j_pos]
            rj = results[j]
            if rj.timestamp - ri.timestamp > th.dup_burst_window_sec:
                break
            if (
                hamming_distance(ri.dhash, rj.dhash) <= th.dup_burst_hamming
                and hamming_distance(ri.center_dhash, rj.center_dhash) <= th.dup_center_burst
            ):
                uf.union(i, j)

    # 2. Global identical clustering across all folders (multi-band hash index + center verification)
    buckets: dict[tuple[int, int], list[int]] = defaultdict(list)
    for i in valid_indices:
        hi = results[i].dhash
        ci = results[i].center_dhash
        seen_candidates: set[int] = set()
        for band_idx, band_val in enumerate(_hash_bands(hi)):
            key = (band_idx, band_val)
            for j in buckets[key]:
                if j in seen_candidates:
                    continue
                seen_candidates.add(j)
                if (
                    hamming_distance(hi, results[j].dhash) <= th.dup_identical_hamming
                    and hamming_distance(ci, results[j].center_dhash) <= th.dup_center_identical
                ):
                    uf.union(i, j)
            buckets[key].append(i)

    clusters: dict[int, list[int]] = defaultdict(list)
    for i in valid_indices:
        clusters[uf.find(i)].append(i)
    return {root: members for root, members in clusters.items() if len(members) > 1}


def classify_all(
    results: list[AnalysisResult],
    config: SortConfig,
) -> list[ClassificationResult]:
    th = get_thresholds(config.sensitivity)

    base_cats: list[Category] = []
    base_reasons: list[list[str]] = []
    qualities: list[float] = []

    for res in results:
        cat, reasons = _evaluate_single(res, config, th)
        base_cats.append(cat)
        base_reasons.append(reasons)
        qualities.append(_composite_quality(res))

    dup_of: list[str | None] = [None] * len(results)

    if config.check_duplicate and len(results) > 1:
        clusters = _cluster_duplicates(results, th)
        for members in clusters.values():
            winner = max(
                members,
                key=lambda idx: (-_RANK[base_cats[idx]], qualities[idx]),
            )

            # Protect cross-subfolder RAW master over identical sharpened JPG copy
            # without ever letting a worse-tier RAW displace a cleaner JPG.
            if not results[winner].unit.is_raw_unit:
                winner_rank = _RANK[base_cats[winner]]
                raw_candidates = [
                    idx for idx in members
                    if results[idx].unit.is_raw_unit
                    and _RANK[base_cats[idx]] <= winner_rank
                    and hamming_distance(results[idx].dhash, results[winner].dhash) <= th.dup_identical_hamming
                ]
                if raw_candidates:
                    winner = max(raw_candidates, key=lambda idx: (-_RANK[base_cats[idx]], qualities[idx]))

            winner_name = results[winner].unit.primary_path.name
            winner_q = qualities[winner]
            winner_is_raw = results[winner].unit.is_raw_unit

            for idx in members:
                if idx == winner:
                    continue
                dup_of[idx] = winner_name
                dist = hamming_distance(results[idx].dhash, results[winner].dhash)
                center_dist = hamming_distance(results[idx].center_dhash, results[winner].center_dhash)
                # Signed-safe score margin works even when winner_q <= 0.
                clearly_inferior = (winner_q - qualities[idx]) > max(35.0, abs(winner_q) * 0.15)
                jpg_shadow_of_raw = winner_is_raw and not results[idx].unit.is_raw_unit

                if (
                    dist <= th.dup_identical_hamming
                    and center_dist <= th.dup_center_identical
                    and (clearly_inferior or jpg_shadow_of_raw)
                ):
                    base_cats[idx] = _worse(base_cats[idx], "kurang")
                    tag = f"duplikat identik dari {winner_name}"
                else:
                    base_cats[idx] = _worse(base_cats[idx], "ragu")
                    tag = f"duplikat dari {winner_name}"

                if base_reasons[idx] == ["tajam"]:
                    base_reasons[idx] = [tag]
                else:
                    base_reasons[idx].append(tag)

    return [
        ClassificationResult(
            analysis=res,
            category=base_cats[i],
            reasons=tuple(base_reasons[i]),
            quality_score=qualities[i],
            duplicate_of=dup_of[i],
        )
        for i, res in enumerate(results)
    ]
