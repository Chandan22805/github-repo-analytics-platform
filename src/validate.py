class DataQualityError(Exception):
    pass

def validate(batch_repo_snapshots, batch_language_snapshots, extra_repo_snapshots, extra_language_snapshots, language_snapshots, repo_snapshots):

    if (len(batch_language_snapshots)+len(extra_language_snapshots) < len(language_snapshots)):
        raise DataQualityError(f"Found less count of language snapshots than the current amount of language snapshots")

    if (len(batch_repo_snapshots) + len(extra_repo_snapshots) < len(repo_snapshots)):
        raise DataQualityError(f"Found less count of repo snapshots than the current amount of repo snapshots")

    if (len(batch_repo_snapshots) < 5):
        raise DataQualityError("Unusually low repo snapshot count")

    if (len(batch_language_snapshots) < 5):
        raise DataQualityError("Unusually low language snapshot count")

    