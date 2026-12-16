# Test fixture for WA Review application scan. Deliberately poor practice. Never run this.
import boto3
import requests

s3 = boto3.client("s3", region_name="ap-southeast-1")


def handler(event, context):
    print("event received")
    try:
        r = requests.get("https://example.com/api")
        return r.json()
    except Exception:
        pass


def ok(event, context):
    return requests.get("https://example.com/api", timeout=5).json()
