import csv
import sqlite3
import glob
import os

DATASET = "dataset"

def load_requests():
    with open(
        os.path.join(DATASET, "marketing_requests.csv"),
        newline="",
        encoding="utf-8"
    ) as file:
        return list(csv.DictReader(file))

def load_database(filename):
    path = os.path.join(DATASET, filename)
    connection = sqlite3.connect(path)
    connection.row_factory = sqlite3.Row

    tables = connection.execute(
        "SELECT name FROM sqlite_master WHERE type='table'"
    ).fetchall()

    data = {}

    for table in tables:
        name = table["name"]
        rows = connection.execute(
            f'SELECT * FROM "{name}"'
        ).fetchall()
        data[name] = [dict(row) for row in rows]

    connection.close()
    return data

def load_all_data():
    requests = load_requests()
    databases = {}

    for path in glob.glob(os.path.join(DATASET, "*.sqlite")):
        filename = os.path.basename(path)
        databases.update(load_database(filename))

    return requests, databases

if __name__ == "__main__":
    requests, databases = load_all_data()

    print("Requests loaded:", len(requests))
    print("Database tables loaded:", list(databases.keys()))

    for table, rows in databases.items():
        print(table, ":", len(rows), "records")
