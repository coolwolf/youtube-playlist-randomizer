import random
import json
import os
from googleapiclient.discovery import build
from google_auth_oauthlib.flow import InstalledAppFlow

SCOPES = ["https://www.googleapis.com/auth/youtube"]
PROGRESS_FILE = "progress.json"

print("YouTube Playlist Randomizer")
print("----------------------------")

# Check for saved progress
if os.path.exists(PROGRESS_FILE):
    with open(PROGRESS_FILE) as f:
        saved = json.load(f)
    print(f"Saved progress found: {saved['done']}/{saved['total']} updated for playlist {saved['playlist_id']}")
    answer = input("Resume from where you left off? (y/n): ").strip().lower()
    if answer == "y":
        PLAYLIST_ID = saved["playlist_id"]
        items = saved["items"]
        start_index = saved["done"]
        print(f"Resuming from item {start_index + 1}...\n")
    else:
        os.remove(PROGRESS_FILE)
        saved = None

if not os.path.exists(PROGRESS_FILE):
    playlist_url = input("URL or ID of playlist: ").strip()
    if "list=" in playlist_url:
        PLAYLIST_ID = playlist_url.split("list=")[1].split("&")[0]
    else:
        PLAYLIST_ID = playlist_url
    print(f"Playlist ID: {PLAYLIST_ID}\n")
    items = None
    start_index = 0

flow = InstalledAppFlow.from_client_secrets_file("client_secret.json", SCOPES)
creds = flow.run_local_server(port=0)
youtube = build("youtube", "v3", credentials=creds)

# Fetch all items if not resuming
if items is None:
    items = []
    req = youtube.playlistItems().list(part="snippet", playlistId=PLAYLIST_ID, maxResults=50)
    while req:
        res = req.execute()
        items.extend(res["items"])
        req = youtube.playlistItems().list_next(req, res)
    random.shuffle(items)
    print(f"Fetched {len(items)} items, starting update...\n")

# Save new positions
for i in range(start_index, len(items)):
    item = items[i]
    try:
        youtube.playlistItems().update(part="snippet", body={
            "id": item["id"],
            "snippet": {
                "playlistId": PLAYLIST_ID,
                "resourceId": item["snippet"]["resourceId"],
                "position": i
            }
        }).execute()
        print(f"{i+1}/{len(items)} updated")
    except Exception as e:
        if "manualSortRequired" in str(e):
            print("\nERROR: Playlist sorting type is not 'Manual'.")
            print("Solution:")
            print("  1. Open your playlist on YouTube")
            print("  2. From the 'Sort' menu at the top right, select 'Manual sorting'")
            print("  3. Run this script again")
            exit(1)
        if "quotaExceeded" in str(e):
            progress = {"playlist_id": PLAYLIST_ID, "items": items, "done": i, "total": len(items)}
            with open(PROGRESS_FILE, "w") as f:
                json.dump(progress, f)
            print(f"\nQuota exceeded at item {i+1}/{len(items)}.")
            print("Progress saved. Run the script again tomorrow to continue.")
            print("(YouTube API quota resets daily at midnight Pacific Time)")
            exit(0)
        raise

# Done — remove progress file if it exists
if os.path.exists(PROGRESS_FILE):
    os.remove(PROGRESS_FILE)
print(f"\nDone! All {len(items)} items updated.")