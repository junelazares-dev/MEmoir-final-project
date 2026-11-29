import json
from urllib.request import Request, urlopen

request = Request(
    "https://api.langsearch.com/v1/web-search",
    data=json.dumps({
        "query": "How does a search API help an AI agent?",
        "count": 10, "contents": {"text": True},
        "freshness": "noLimit"
    }).encode(),
    headers={
        "Authorization": "Bearer sk-c834dac89968429b8b0dfe43998bb07f",
        "Content-Type": "application/json"
    }
)
with urlopen(request, timeout=30) as response:
    print(json.load(response))