import logging 

logger = logging.getLogger(__name__)

MIN_SNAPSHOTS = 5

class DataQualityError(Exception):
    pass

def validate(batch, extra_repo_snapshots, extra_language_snapshots, language_metrics, repo_metrics, today):

    errors = []
    repo_ids = []

    if (len(batch.language_snapshots)+len(extra_language_snapshots) < sum(len(d) for d in language_metrics.values())):
        logger.warning("Found less count of language snapshots than the current amount of language snapshots")

    if (len(batch.repo_snapshots) + len(extra_repo_snapshots) < len(repo_metrics)):
        errors.append("Found less count of repo snapshots than the current amount of repo snapshots")

    if (len(batch.repo_snapshots)+len(extra_repo_snapshots) < MIN_SNAPSHOTS):
        errors.append("Unusually low repo snapshot count")

    if (len(batch.language_snapshots)+len(extra_language_snapshots) < MIN_SNAPSHOTS):
        errors.append("Unusually low language snapshot count")

    for snapshot in batch.repo_snapshots :
        if snapshot[1] != today:
            errors.append(f"Repo {snapshot[0]}'s date does not match today's date")

        if snapshot[2] < 0 or snapshot[3] < 0 or snapshot[4] < 0:
            errors.append(f"Negative stats found for the repo {snapshot[0]}") 

        previous = repo_metrics.get(snapshot[0])       
        if previous:
            old_stars = previous[0]
            if old_stars and abs(snapshot[2] - old_stars) / old_stars > 0.5:
                repo_ids.append(snapshot[0])
             
    for snapshot in batch.language_snapshots :
        if snapshot[1] != today:
            errors.append(f"Language snapshots of repo {snapshot[0]} date does not match today's date") 

        if snapshot[3] < 0:
            errors.append(f"Number of bytes is negative for the language {snapshot[2]} in the repo {snapshot[0]}")

    if errors:
        raise DataQualityError("\n".join(errors))

    if repo_ids:
        changed = ", ".join(map(str, repo_ids))
        logger.warning(f"{len(repo_ids)} repos changed >50% in stars: {changed}")