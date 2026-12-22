"""Rotate only inside the transaction that publishes a different, validated scan."""
import json

FORMAT = 12
TABLES = ("git_previous_scan", "git_previous_finding", "git_lineage")


def initialize(db):
    db.execute("""CREATE TABLE IF NOT EXISTS git_previous_scan (
        project TEXT, checkout TEXT, info TEXT NOT NULL, PRIMARY KEY(project,checkout))""")
    db.execute("""CREATE TABLE IF NOT EXISTS git_previous_finding (
        project TEXT, checkout TEXT, key TEXT, item TEXT NOT NULL, PRIMARY KEY(project,checkout,key))""")
    db.execute("""CREATE TABLE IF NOT EXISTS git_lineage (
        project TEXT, checkout TEXT, path TEXT, item TEXT NOT NULL, PRIMARY KEY(project,checkout,path))""")


def scope(info):
    config = info.get("config", {})
    return info.get("format"), *(config.get(k) for k in ("quick", "prefix", "exclude", "limit"))


def rotate(db, project, slot, old, new, chains):
    args = project, slot
    for table in TABLES:
        db.execute(f"DELETE FROM {table} WHERE project=? AND checkout=?", args)
    if old and scope(old) == scope(new):
        for table in ("scan", "finding"):
            db.execute(f"INSERT INTO git_previous_{table} SELECT * FROM git_{table} "
                       "WHERE project=? AND checkout=?", args)
    db.executemany("INSERT INTO git_lineage VALUES (?,?,?,?)",
                   ((project, slot, path, json.dumps(line)) for path, line in chains.items()))
