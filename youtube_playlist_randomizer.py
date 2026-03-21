import json
import logging
import os
import random
import time
from typing import Dict, List, Optional, Tuple

from google.auth.transport.requests import Request
from google.oauth2.credentials import Credentials
from google_auth_oauthlib.flow import InstalledAppFlow
from googleapiclient.discovery import build
from googleapiclient.errors import HttpError

SCOPES = ["https://www.googleapis.com/auth/youtube"]
PROGRESS_FILE = "progress.json"
TOKEN_FILE = "token.json"
CLIENT_SECRET_FILE = "client_secret.json"
LOG_FILE = "playlist_randomizer.log"

MAX_RETRIES = 5
RETRYABLE_STATUS_CODES = {500, 502, 503, 504}


def setup_logging() -> None:
    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s | %(levelname)s | %(message)s",
        handlers=[
            logging.FileHandler(LOG_FILE, encoding="utf-8"),
            logging.StreamHandler()
        ]
    )


def extract_playlist_id(value: str) -> str:
    value = value.strip()
    if "list=" in value:
        return value.split("list=")[1].split("&")[0]
    return value


def load_all_progress() -> Dict:
    if not os.path.exists(PROGRESS_FILE):
        return {}

    try:
        with open(PROGRESS_FILE, "r", encoding="utf-8") as f:
            data = json.load(f)
            if isinstance(data, dict):
                return data
    except Exception as e:
        logging.warning("progress.json could not be read: %s", e)

    return {}


def save_all_progress(progress_data: Dict) -> None:
    with open(PROGRESS_FILE, "w", encoding="utf-8") as f:
        json.dump(progress_data, f, ensure_ascii=False, indent=2)


def remove_playlist_progress(playlist_id: str) -> None:
    all_progress = load_all_progress()
    if playlist_id in all_progress:
        del all_progress[playlist_id]

        if all_progress:
            save_all_progress(all_progress)
        elif os.path.exists(PROGRESS_FILE):
            os.remove(PROGRESS_FILE)


def clear_all_progress() -> None:
    if os.path.exists(PROGRESS_FILE):
        os.remove(PROGRESS_FILE)


def get_youtube_client():
    creds = None

    if os.path.exists(TOKEN_FILE):
        try:
            creds = Credentials.from_authorized_user_file(TOKEN_FILE, SCOPES)
        except Exception as e:
            logging.warning("token.json could not be read: %s", e)
            creds = None

    if creds and creds.expired and creds.refresh_token:
        try:
            creds.refresh(Request())
            with open(TOKEN_FILE, "w", encoding="utf-8") as token_file:
                token_file.write(creds.to_json())
        except Exception as e:
            logging.warning("Stored token could not be refreshed: %s", e)
            creds = None

    if not creds or not creds.valid:
        logging.info("OAuth login required.")
        flow = InstalledAppFlow.from_client_secrets_file(CLIENT_SECRET_FILE, SCOPES)
        creds = flow.run_local_server(port=0)

        with open(TOKEN_FILE, "w", encoding="utf-8") as token_file:
            token_file.write(creds.to_json())

    return build("youtube", "v3", credentials=creds)


def execute_with_retry(request_callable, action_name: str):
    for attempt in range(1, MAX_RETRIES + 1):
        try:
            return request_callable()
        except HttpError as e:
            status = getattr(e.resp, "status", None)
            error_text = str(e)

            if "quotaExceeded" in error_text:
                raise

            if status in RETRYABLE_STATUS_CODES and attempt < MAX_RETRIES:
                wait_seconds = 2 ** (attempt - 1)
                logging.warning(
                    "%s failed with HTTP %s. Retry %s/%s in %s sec.",
                    action_name, status, attempt, MAX_RETRIES, wait_seconds
                )
                time.sleep(wait_seconds)
                continue

            raise
        except (OSError, TimeoutError, ConnectionError) as e:
            if attempt < MAX_RETRIES:
                wait_seconds = 2 ** (attempt - 1)
                logging.warning(
                    "%s failed with network error (%s). Retry %s/%s in %s sec.",
                    action_name, e, attempt, MAX_RETRIES, wait_seconds
                )
                time.sleep(wait_seconds)
                continue
            raise


def get_playlist_info(youtube, playlist_id: str) -> Tuple[str, int]:
    req = youtube.playlists().list(
        part="snippet,contentDetails",
        id=playlist_id,
        maxResults=1
    )

    res = execute_with_retry(req.execute, "Fetch playlist info")
    items = res.get("items", [])

    if not items:
        raise ValueError("Playlist not found or not accessible.")

    playlist = items[0]
    title = playlist["snippet"].get("title", "(Untitled playlist)")
    item_count = playlist["contentDetails"].get("itemCount", 0)
    return title, item_count


def fetch_playlist_items(youtube, playlist_id: str) -> List[Dict]:
    items: List[Dict] = []

    req = youtube.playlistItems().list(
        part="snippet",
        playlistId=playlist_id,
        maxResults=50
    )

    while req:
        res = execute_with_retry(req.execute, "Fetch playlist items")

        for item in res.get("items", []):
            snippet = item.get("snippet", {})
            resource = snippet.get("resourceId", {})

            video_id = resource.get("videoId")
            if not video_id:
                continue

            items.append({
                "playlist_item_id": item["id"],
                "video_id": video_id,
                "title": snippet.get("title", "")
            })

        req = youtube.playlistItems().list_next(req, res)

    return items


def save_progress_for_quota(playlist_id: str, items: List[Dict], done_index: int) -> None:
    all_progress = load_all_progress()
    all_progress[playlist_id] = {
        "playlist_id": playlist_id,
        "items": items,
        "done": done_index,
        "total": len(items)
    }
    save_all_progress(all_progress)


def format_playlist_line(index: int, done: int, total: int, playlist_id: str, title: str) -> str:
    return f"[{index:02d}]) [{done:04d}/{total:04d}] | [{playlist_id}] | {title}"


def prompt_choice(prompt_text: str, valid_choices: List[str]) -> str:
    valid = {choice.lower() for choice in valid_choices}

    while True:
        answer = input(prompt_text).strip().lower()
        if answer in valid:
            return answer
        print(f"Please enter one of: {', '.join(valid_choices)}")


def prompt_integer(prompt_text: str, min_value: int, max_value: int) -> int:
    while True:
        value = input(prompt_text).strip()
        if value.isdigit():
            number = int(value)
            if min_value <= number <= max_value:
                return number
        print(f"Please enter a number between {min_value} and {max_value}.")


def prompt_invalid_saved_progress_action(playlist_title: str, playlist_id: str) -> str:
    print("Saved progress for this playlist is incomplete or invalid.\n")
    print("Options:")
    print("  [R] Re-fetch this playlist and start over")
    print("  [S] Skip this playlist")
    print("  [F] Forget this saved progress")
    print("  [Q] Quit")

    answer = prompt_choice("Select option: ", ["R", "S", "F", "Q"])
    logging.info(
        "Invalid saved progress action for playlist '%s' (%s): %s",
        playlist_title,
        playlist_id,
        answer.upper()
    )
    return answer


def update_playlist_positions(
    youtube,
    playlist_id: str,
    playlist_title: str,
    items: List[Dict],
    start_index: int
) -> None:
    for i in range(start_index, len(items)):
        item = items[i]
        title = item.get("title", "").strip()

        try:
            req = youtube.playlistItems().update(
                part="snippet",
                body={
                    "id": item["playlist_item_id"],
                    "snippet": {
                        "playlistId": playlist_id,
                        "resourceId": {
                            "kind": "youtube#video",
                            "videoId": item["video_id"]
                        },
                        "position": i
                    }
                }
            )

            execute_with_retry(req.execute, f"Update item {i + 1}/{len(items)}")

            if title:
                logging.info("%s | %s/%s updated | %s", playlist_title, i + 1, len(items), title)
            else:
                logging.info("%s | %s/%s updated", playlist_title, i + 1, len(items))

        except Exception as e:
            error_text = str(e)

            if "manualSortRequired" in error_text:
                logging.error("Playlist sorting type is not Manual.")
                print("\nERROR: Playlist sorting type is not 'Manual'.")
                print("Solution:")
                print("  1. Open your playlist on YouTube")
                print("  2. From the 'Sort' menu, select 'Manual'")
                print("  3. Run this script again")
                raise SystemExit(1)

            if "quotaExceeded" in error_text:
                save_progress_for_quota(playlist_id, items, i)
                logging.warning(
                    "Quota exceeded for playlist '%s' at item %s/%s.",
                    playlist_title, i + 1, len(items)
                )

                print(f"\nQuota exceeded at item {i + 1}/{len(items)}.")
                print("Progress saved for this playlist.")
                print("Run the script again tomorrow to continue.")
                print("(YouTube API quota resets daily at midnight Pacific Time)")
                raise SystemExit(0)

            logging.exception("Unexpected error while updating playlist item.")
            raise

    remove_playlist_progress(playlist_id)
    logging.info("Finished playlist '%s'. %s items updated.", playlist_title, len(items))
    print(f"\nDone! All {len(items)} items updated.")


def prepare_saved_playlist_entries(youtube, all_progress: Dict) -> List[Dict]:
    entries = []

    for playlist_id, saved in all_progress.items():
        saved_done = saved.get("done", 0)
        saved_total = saved.get("total", 0)
        saved_items = saved.get("items", [])

        try:
            title, current_count = get_playlist_info(youtube, playlist_id)
        except Exception:
            title = "(Title unavailable)"
            current_count = saved_total

        entries.append({
            "playlist_id": playlist_id,
            "title": title,
            "done": saved_done,
            "total": saved_total if saved_total else len(saved_items),
            "current_count": current_count,
            "items": saved_items,
        })

    entries.sort(key=lambda x: x["title"].lower())
    return entries


def choose_saved_or_new_playlist(youtube) -> Tuple[str, Optional[str], Optional[str], Optional[List[Dict]], int]:
    """
    Returns:
      ("resume", playlist_id, playlist_title, items, start_index)
      ("new", None, None, None, 0)
      ("quit", None, None, None, 0)
    """
    while True:
        all_progress = load_all_progress()
        if not all_progress:
            return "new", None, None, None, 0

        entries = prepare_saved_playlist_entries(youtube, all_progress)

        print("Unfinished playlists:\n")
        for idx, entry in enumerate(entries, start=1):
            print(format_playlist_line(
                idx,
                entry["done"],
                entry["total"],
                entry["playlist_id"],
                entry["title"]
            ))

        print("\nOptions:")
        print("  [number] Resume a playlist")
        print("  [N]      Work on a new playlist")
        print("  [F]      Forget one playlist")
        print("  [A]      Forget all unfinished playlists")
        print("  [Q]      Quit")

        answer = input("Select option: ").strip()

        if answer.isdigit():
            selected_index = int(answer)
            if 1 <= selected_index <= len(entries):
                selected = entries[selected_index - 1]
                playlist_id = selected["playlist_id"]
                playlist_title = selected["title"]
                items = selected.get("items", [])
                start_index = selected.get("done", 0)

                if items:
                    logging.info(
                        "User selected unfinished playlist '%s' (%s), resuming from %s/%s.",
                        playlist_title,
                        playlist_id,
                        start_index,
                        selected.get("total", len(items))
                    )
                    return "resume", playlist_id, playlist_title, items, start_index

                action = prompt_invalid_saved_progress_action(playlist_title, playlist_id)

                if action == "r":
                    logging.info(
                        "User chose to re-fetch invalid saved progress for playlist '%s' (%s).",
                        playlist_title,
                        playlist_id
                    )
                    return "resume", playlist_id, playlist_title, [], 0

                if action == "s":
                    logging.info(
                        "User skipped invalid saved progress for playlist '%s' (%s).",
                        playlist_title,
                        playlist_id
                    )
                    print()
                    continue

                if action == "f":
                    remove_playlist_progress(playlist_id)
                    logging.info(
                        "User forgot invalid saved progress for playlist '%s' (%s).",
                        playlist_title,
                        playlist_id
                    )
                    print()
                    continue

                if action == "q":
                    return "quit", None, None, None, 0

            else:
                print(f"Please enter a number between 1 and {len(entries)}.\n")
                continue

        answer = answer.strip().lower()

        if answer == "n":
            return "new", None, None, None, 0

        if answer == "f":
            number = prompt_integer(
                f"Enter playlist number to forget (1-{len(entries)}): ",
                1,
                len(entries)
            )
            selected = entries[number - 1]
            remove_playlist_progress(selected["playlist_id"])
            logging.info(
                "User forgot playlist '%s' (%s).",
                selected["title"],
                selected["playlist_id"]
            )
            print("Saved progress removed.\n")
            continue

        if answer == "a":
            confirm = prompt_choice(
                "Are you sure you want to forget all unfinished playlists? (Y/N): ",
                ["Y", "N"]
            )
            if confirm == "y":
                clear_all_progress()
                logging.info("User forgot all unfinished playlists.")
                print("All unfinished playlists have been removed.\n")
            else:
                print()
            continue

        if answer == "q":
            return "quit", None, None, None, 0

        print("Invalid selection.\n")


def prompt_for_new_playlist(youtube) -> Tuple[str, str]:
    playlist_input = input("URL or ID of playlist: ").strip()
    playlist_id = extract_playlist_id(playlist_input)

    if not playlist_id:
        print("ERROR: Playlist ID is empty.")
        raise SystemExit(1)

    try:
        playlist_title, playlist_count = get_playlist_info(youtube, playlist_id)
    except Exception as e:
        logging.exception("Could not fetch playlist info.")
        print(f"ERROR: Could not fetch playlist info: {e}")
        raise SystemExit(1)

    print(f"Playlist ID   : {playlist_id}")
    print(f"Playlist Title: {playlist_title}")
    print(f"Item Count    : {playlist_count}\n")

    return playlist_id, playlist_title


def main() -> None:
    setup_logging()

    print("YouTube Playlist Randomizer")
    print("----------------------------")

    youtube = get_youtube_client()

    mode, playlist_id, playlist_title, items, start_index = choose_saved_or_new_playlist(youtube)

    if mode == "quit":
        print("Bye.")
        return

    if mode == "new":
        playlist_id, playlist_title = prompt_for_new_playlist(youtube)
        items = None
        start_index = 0

    if items is None or len(items) == 0:
        if mode == "resume":
            print(f"Re-fetching playlist: {playlist_title}")
            print("Saved progress will be discarded and the playlist will be shuffled again.\n")

        try:
            items = fetch_playlist_items(youtube, playlist_id)
        except Exception as e:
            logging.exception("Could not fetch playlist items.")
            print(f"ERROR: Could not fetch playlist items: {e}")
            raise SystemExit(1)

        if not items:
            print("No playlist items found.")
            raise SystemExit(1)

        random.shuffle(items)
        start_index = 0
        logging.info("Fetched and shuffled %s items for playlist '%s'.", len(items), playlist_title)
        print(f"Fetched {len(items)} items, starting update...\n")
    else:
        print(f"Resuming playlist: {playlist_title}")
        print(f"Resuming from item {start_index + 1}...\n")

    update_playlist_positions(
        youtube=youtube,
        playlist_id=playlist_id,
        playlist_title=playlist_title,
        items=items,
        start_index=start_index
    )


if __name__ == "__main__":
    main()