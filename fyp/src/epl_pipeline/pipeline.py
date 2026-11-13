"""Pipeline orchestration, descriptive reporting and artifact verification."""

from collections import Counter
from datetime import datetime, timezone
from pathlib import Path
from statistics import correlation

from .acquisition import parse_source, safe_name, season_code
from .cleaning import ISSUE_FIELDS, MATCH_FIELDS, clean_season, coverage, load_aliases
from .features import CORE_COLUMNS, EXPERIMENTAL_COLUMNS, FEATURE_FIELDS, LABEL_FIELDS, build_features, mean
from .io import read_csv, read_json, sha256, write_csv, write_json


def validate_config(config):
    required = {"configuration_version", "seasons", "splits", "readiness", "window", "cutoff", "reset_each_season", "team_mapping"}
    if not required.issubset(config):
        raise ValueError(f"Missing config fields: {sorted(required - config.keys())}")
    seasons = config["seasons"]
    if not seasons or seasons != sorted(set(seasons)):
        raise ValueError("Seasons must be nonempty, unique and chronological")
    for s in seasons:
        season_code(s)
    splits = config["splits"]
    if set(splits) != {"train", "validation", "test"}:
        raise ValueError("Exactly train/validation/test split groups are required")
    flattened = [s for name in ("train", "validation", "test") for s in splits[name]]
    if flattened != seasons or any(not splits[k] for k in splits):
        raise ValueError("Split seasons must partition coverage exactly in chronological order")
    if config["window"] != 5 or config["cutoff"] != "strictly_prior_date" or config["reset_each_season"] is not True:
        raise ValueError("v1 requires window=5, strictly_prior_date and season reset; changing semantics requires a new feature spec")
    if set(config["readiness"]) != {"general_min", "venue_min", "opponent_min"} or any(
        type(v) is not int or not 0 <= v <= 5 for v in config["readiness"].values()):
        raise ValueError("Readiness thresholds must be integer window counts between 0 and 5")
    if config.get("eda_outcome_splits") != ["train"]:
        raise ValueError("Increment 1 outcome EDA is restricted to training data")


def descriptive_eda(matches, features, split_lookup):
    train = [m for m in matches if split_lookup[m["season"]] == "train"]
    results = Counter(m["result"] for m in train)
    team_rows = []
    for season in sorted({m["season"] for m in train}):
        season_matches = [m for m in train if m["season"] == season]
        teams = sorted({m[s + "_team_id"] for m in season_matches for s in ("home", "away")})
        for team in teams:
            games = [(m, side) for m in season_matches for side in ("home", "away") if m[side + "_team_id"] == team]
            gf = [m[side + "_goals"] for m, side in games]
            ga = [m[("away" if side == "home" else "home") + "_goals"] for m, side in games]
            team_rows.append(dict(season=season, team_id=team, matches=len(games), goals_for_avg=mean(gf),
                goals_against_avg=mean(ga), ppg=mean(3 if f > a else 1 if f == a else 0 for f, a in zip(gf, ga))))
    feature_rows = []
    by_id = {m["match_id"]: m for m in train}
    for column in CORE_COLUMNS + EXPERIMENTAL_COLUMNS:
        pairs = [(f[column], by_id[f["match_id"]]["home_goals"]) for f in features if f["match_id"] in by_id and f[column] is not None]
        values = [p[0] for p in pairs]
        try:
            corr = correlation(values, [p[1] for p in pairs]) if len(pairs) >= 2 else None
        except (ValueError, ArithmeticError):
            corr = None
        feature_rows.append(dict(feature=column, group="core" if column in CORE_COLUMNS else "experimental",
            nonmissing_count=len(values), mean=mean(values), minimum=min(values, default=None), maximum=max(values, default=None),
            descriptive_correlation_home_goals=corr))
    return ({"scope": "training only; descriptive, no feature selection or predictive evaluation",
        "training_matches": len(train), "result_counts": dict(results),
        "result_proportions": {k: results[k] / len(train) if train else None for k in ("H", "D", "A")},
        "total_goal_distribution": dict(sorted(Counter(m["home_goals"] + m["away_goals"] for m in train).items())),
        "home_goals_mean": mean(m["home_goals"] for m in train), "away_goals_mean": mean(m["away_goals"] for m in train)}, team_rows, feature_rows)


def run_pipeline(root, snapshot, config_path, dataset_version):
    root, snapshot = Path(root), Path(snapshot)
    config = read_json(config_path)
    validate_config(config)
    manifest = read_json(snapshot / "manifest.json")
    if not manifest.get("complete"):
        raise ValueError("Snapshot acquisition is incomplete; use a complete snapshot")
    sources = manifest["sources"]
    if sorted(s["season"] for s in sources) != config["seasons"]:
        raise ValueError("Snapshot season coverage differs from configured coverage")
    aliases_path = root / config["team_mapping"]
    aliases = load_aliases(aliases_path)
    matches, quarantined, duplicates, warnings, metadata = [], [], [], [], []
    for source in sources:
        safe_name(source["filename"])
        data = (snapshot / source["filename"]).read_bytes()
        if sha256(data) != source["sha256"]:
            raise ValueError(f"Snapshot checksum mismatch: {source['filename']}")
        rows, _, _ = parse_source(data)
        if len(rows) != source["original_row_count"]:
            raise ValueError("Original row count mismatch")
        accepted, q, d, w, counts = clean_season(rows, source, aliases)
        matches.extend(accepted)
        quarantined.extend(q)
        duplicates.extend(d)
        warnings.extend(w)
        metadata.append({**source, **counts, "configuration_version": config["configuration_version"], "dataset_version": dataset_version})
    matches.sort(key=lambda m: (m["season"], m["match_date"], m["match_id"]))
    features, labels = build_features(matches, config)
    lookup = {s: k for k, seasons in config["splits"].items() for s in seasons}
    splits = [dict(match_id=m["match_id"], season=m["season"], match_date=m["match_date"],
                   split=lookup[m["season"]], split_status=config["split_status"]) for m in matches]
    seasons_report = []
    missing = []
    for season in config["seasons"]:
        current = [m for m in matches if m["season"] == season]
        current_features = [f for f in features if f["season"] == season]
        cov = coverage(current)
        counts = next(s for s in metadata if s["season"] == season)
        seasons_report.append({"season": season, "split": lookup[season], **cov,
            **{k: counts[k] for k in ("original_row_count", "accepted_row_count", "quarantined_row_count", "duplicate_row_count", "warning_count")},
            "core_ready_count": sum(f["core_ready"] for f in current_features),
            "matches_with_core_missing": sum(f["core_feature_missing_count"] > 0 for f in current_features),
            "matches_with_experimental_missing": sum(f["experimental_feature_missing_count"] > 0 for f in current_features),
            "date_only_count": sum(m["time_precision"] == "date_only" for m in current),
            "source_stat_missing": {c: sum(m[c] is None for m in current) for c in ("home_shots", "away_shots", "home_shots_on_target", "away_shots_on_target")}})
        for column in CORE_COLUMNS + EXPERIMENTAL_COLUMNS:
            count = sum(f[column] is None for f in current_features)
            missing.append(dict(season=season, feature=column, group="core" if column in CORE_COLUMNS else "experimental",
                matches=len(current_features), missing_count=count, missing_fraction=count / len(current_features) if current_features else None))
    blocking = []
    if quarantined:
        blocking.append("Unresolved quarantined input rows")
    for s in seasons_report:
        if not s["complete_structure"]:
            blocking.append(f"Incomplete/inconsistent season structure: {s['season']}")
    eda, team_eda, feature_eda = descriptive_eda(matches, features, lookup)
    out = root / "data/processed" / safe_name(dataset_version)
    report_dir = root / "reports" / dataset_version
    if out.exists() or report_dir.exists():
        raise ValueError("Dataset/report version already exists; choose a new version to avoid overwriting")
    out.mkdir(parents=True)
    report_dir.mkdir(parents=True)
    write_csv(out / "matches.csv", matches, MATCH_FIELDS)
    write_csv(out / "features.csv", features, FEATURE_FIELDS)
    write_csv(out / "labels.csv", labels, LABEL_FIELDS)
    write_csv(out / "splits.csv", splits, ["match_id", "season", "match_date", "split", "split_status"])
    for name, rows in (("quarantine", quarantined), ("duplicates", duplicates), ("warnings", warnings)):
        write_csv(report_dir / f"{name}.csv", rows, ISSUE_FIELDS)
    write_csv(report_dir / "feature_missingness.csv", missing, ["season", "feature", "group", "matches", "missing_count", "missing_fraction"])
    write_csv(report_dir / "training_team_summary.csv", team_eda, ["season", "team_id", "matches", "goals_for_avg", "goals_against_avg", "ppg"])
    write_csv(report_dir / "training_feature_summary.csv", feature_eda, ["feature", "group", "nonmissing_count", "mean", "minimum", "maximum", "descriptive_correlation_home_goals"])
    write_json(report_dir / "training_eda.json", eda)
    write_json(out / "configuration.json", config)
    (out / "team_aliases.csv").write_bytes(aliases_path.read_bytes())
    summary = {"dataset_version": dataset_version, "configuration_version": config["configuration_version"],
        "created_at_utc": datetime.now(timezone.utc).isoformat(), "snapshot_id": manifest["snapshot_id"],
        "configuration_sha256": sha256(Path(config_path).read_bytes()), "team_mapping_sha256": sha256(aliases_path.read_bytes()),
        "split_status": config["split_status"], "status": "passed" if not blocking else "blocked",
        "blocking_errors": blocking, "seasons": seasons_report, "total_accepted": len(matches),
        "total_quarantined": len(quarantined), "total_duplicates": len(duplicates), "total_warnings": len(warnings),
        "core_ready_count": sum(f["core_ready"] for f in features),
        "core_features": CORE_COLUMNS, "experimental_features": EXPERIMENTAL_COLUMNS,
        "limitations": ["Historical CSV values may have been revised after the fixture; publication timestamps are not verified.",
            "Source calendar dates are used; source timezone is not verified and no UTC kickoff is invented.",
            "Season envelopes and round-robin structure are checked; independent official season rosters are not archived.",
            "Rest days cover EPL only; histories reset each season.",
            "Opponent-adjusted PPG is experimental and has not been predictively validated.",
            "All accepted matches are retained; Increment 2 filtering is not applied."]}
    write_json(report_dir / "quality_summary.json", summary)
    write_json(out / "source_metadata.json", metadata)
    write_json(out / "artifact_hashes.json", {p.name: sha256(p.read_bytes()) for p in sorted(out.iterdir()) if p.is_file()})
    verify_dataset(out)
    return summary


def verify_dataset(folder):
    folder = Path(folder)
    hashes = read_json(folder / "artifact_hashes.json")
    for name, expected in hashes.items():
        safe_name(name)
        if sha256((folder / name).read_bytes()) != expected:
            raise ValueError(f"Output checksum mismatch: {name}")
    matches, features, labels, splits = [read_csv(folder / f"{name}.csv") for name in ("matches", "features", "labels", "splits")]
    ids = [m["match_id"] for m in matches]
    if len(ids) != len(set(ids)) or any([r["match_id"] for r in table] != ids for table in (features, labels, splits)):
        raise ValueError("Artifact match IDs differ or are duplicated")
    if features and list(features[0]) != FEATURE_FIELDS:
        raise ValueError("Feature allowlist violation")
    for row in features:
        for side in ("home", "away"):
            prior = row[f"{side}_max_history_date"]
            if prior and prior >= row["match_date"]:
                raise ValueError("Prior-state date violation")
    return len(ids)
