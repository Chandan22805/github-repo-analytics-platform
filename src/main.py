import logging
import sys
import time
from datetime import date

from archive import export_to_s3
from db import (
    clean_up_db, 
    get_all_companies, 
    get_connection,
    get_last_run,
    get_latest_language_metrics,
    get_latest_repo_metrics
    
)
from extract import extract
from github_client import GitHubClient
from load import load
from transform import carry_forward, transform
from validate import validate

logging.basicConfig(
    level = logging.INFO,
    format = "%(asctime)s - %(levelname)s - %(message)s",
    handlers=[
        logging.StreamHandler()
    ]
)

logger = logging.getLogger(__name__)

def run_pipeline(usernames=None):
    start_time = time.time()
    conn = get_connection()
    logger.info("Starting Phase-I of ingestion pipeline")

    try:
        client = GitHubClient()
        today = date.today()
        latest_repo_metrics = get_latest_repo_metrics(conn)
        latest_language_metrics = get_latest_language_metrics(conn)
        usernames = usernames or []
        companies = list(dict.fromkeys(get_all_companies(conn) + usernames))
        last_run = get_last_run(conn)
        logger.info(f"Companies to process: {len(companies)}")

    finally:
        conn.close()
        logger.info("Phase-I completed : Database fetch completed successfully")

    logger.info("Starting Phase-II of ingestion pipeline")
    conn = None
    try:
        repos = extract(client, companies, last_run)
        batch = transform(repos ,companies, today)
        extra_repo_snapshots, extra_language_snapshots = carry_forward(batch, latest_repo_metrics, latest_language_metrics, today)
        
        conn = get_connection()
        
        load(conn, batch, extra_repo_snapshots, extra_language_snapshots)
        validate(batch, extra_repo_snapshots, extra_language_snapshots, latest_language_metrics, latest_repo_metrics, today)

        export_to_s3(conn)
        clean_up_db(conn)

        end_time = time.time()
        duration = end_time - start_time
        
        logger.info(
            f"""
            Pipeline run summary
            --------------------
            Companies processed: {len(companies)}
            Repos updated: {len(batch.changed_repo_ids)}
            Repo snapshots written: {len(batch.repo_snapshots)+ len(extra_repo_snapshots)}
            Language snapshots written: {len(batch.language_snapshots)+ len(extra_language_snapshots)}
            Duration: {duration:.2f} seconds
            """
        )

        logger.info("Committing transaction")
        conn.commit()

        logger.info("Phase-II completed : Ingestion completed successfully")

    except Exception:
        if conn:
            conn.rollback()
        raise

    finally:
        if conn:
            conn.close()

if __name__ == "__main__":
    companies = sys.argv[1:]
    if companies:
        run_pipeline(companies)
    else:
        run_pipeline()