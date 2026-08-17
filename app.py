"""
Command Line Interface (CLI) for Facebook Group Campaign Manager
Enables headless campaign execution, account configuration, group syncing, and CSV exports.
"""

import sys
import argparse
from typing import Dict, Any

from database import DatabaseManager
from graph_api import FacebookGraphAPI
from campaign_runner import CampaignRunner
from template_engine import TemplateEngine


def main():
    parser = argparse.ArgumentParser(
        description="Facebook Group Campaign Manager CLI (Official Graph API)",
        formatter_class=argparse.RawTextHelpFormatter
    )
    subparsers = parser.add_subparsers(dest="command", help="Available subcommands")

    # 1. Accounts command
    acc_parser = subparsers.add_parser("accounts", help="Manage Facebook API accounts")
    acc_sub = acc_parser.add_subparsers(dest="acc_action")
    acc_sub.add_parser("list", help="List all saved accounts")
    add_acc = acc_sub.add_parser("add", help="Add a new account token")
    add_acc.add_argument("--name", required=True, help="Friendly name for this account")
    add_acc.add_argument("--token", required=True, help="Facebook Graph API Access Token")

    # 2. Groups command
    grp_parser = subparsers.add_parser("groups", help="Manage and sync Facebook Groups")
    grp_sub = grp_parser.add_subparsers(dest="grp_action")
    sync_grp = grp_sub.add_parser("sync", help="Sync groups from Graph API")
    sync_grp.add_argument("--account-id", type=int, required=True, help="Account ID to sync groups for")
    list_grp = grp_sub.add_parser("list", help="List saved groups")
    list_grp.add_argument("--account-id", type=int, required=True, help="Account ID")

    # 3. Campaigns command
    camp_parser = subparsers.add_parser("campaigns", help="Manage campaigns")
    camp_sub = camp_parser.add_subparsers(dest="camp_action")
    camp_sub.add_parser("list", help="List all saved campaigns")

    # 4. Run command
    run_parser = subparsers.add_parser("run", help="Execute a campaign")
    run_parser.add_argument("--campaign-id", type=int, required=True, help="ID of the campaign to execute")

    # 5. Export command
    exp_parser = subparsers.add_parser("export", help="Export logs to CSV")
    exp_parser.add_argument("--output", default="campaign_logs.csv", help="Destination CSV file path")
    exp_parser.add_argument("--campaign-id", type=int, default=None, help="Filter by specific campaign ID")

    # 6. Template Test command
    test_parser = subparsers.add_parser("test-template", help="Test dynamic template parsing and spintax")
    test_parser.add_argument("--template", required=True, help="Message template text")

    args = parser.parse_args()
    db = DatabaseManager()

    if args.command == "accounts":
        if args.acc_action == "list":
            accounts = db.get_accounts()
            print(f"\n--- Registered Accounts ({len(accounts)}) ---")
            for acc in accounts:
                print(f"[{acc['id']}] {acc['name']} (FB User ID: {acc.get('fb_user_id') or 'N/A'}) - Added: {acc['created_at']}")
        elif args.acc_action == "add":
            api = FacebookGraphAPI(args.token)
            valid, user_data, msg = api.validate_token()
            user_id = user_data.get("id") if valid else None
            acc_id = db.add_account(name=args.name, access_token=args.token, fb_user_id=user_id)
            print(f"Account '{args.name}' added with ID: {acc_id}. Validation: {msg}")

    elif args.command == "groups":
        if args.grp_action == "sync":
            account = db.get_account(args.account_id)
            if not account:
                print(f"Error: Account ID {args.account_id} not found.")
                sys.exit(1)
            api = FacebookGraphAPI(account["access_token"])
            print("Fetching groups from Facebook Graph API...")
            success, groups, msg = api.fetch_groups()
            if success:
                count = db.sync_groups_for_account(args.account_id, groups)
                print(f"Synced {count} groups for account '{account['name']}'.")
            else:
                print(f"Sync failed: {msg}")
        elif args.grp_action == "list":
            groups = db.get_groups_for_account(args.account_id)
            print(f"\n--- Groups for Account {args.account_id} ({len(groups)}) ---")
            for g in groups:
                print(f"[{g['group_id']}] {g['group_name']} | Privacy: {g.get('privacy')} | Members: {g.get('member_count')}")

    elif args.command == "campaigns":
        if args.camp_action == "list":
            camps = db.get_campaigns()
            print(f"\n--- Saved Campaigns ({len(camps)}) ---")
            for c in camps:
                print(f"[{c['id']}] {c['name']} | Media: {c['media_type']} | Targets: {c['target_count']} | Account: {c.get('account_name') or 'None'}")

    elif args.command == "run":
        campaign = db.get_campaign(args.campaign_id)
        if not campaign:
            print(f"Error: Campaign ID {args.campaign_id} not found.")
            sys.exit(1)

        account = db.get_account(campaign["account_id"])
        if not account:
            print(f"Error: Associated Account ID {campaign['account_id']} not found.")
            sys.exit(1)

        runner = CampaignRunner(db)
        print(f"Launching campaign '{campaign['name']}'...")

        def on_log(msg: str, level: str):
            print(msg)

        def on_progress(cur: int, tot: int, txt: str):
            pass

        finished_event = [False]
        def on_finished(summary: Dict[str, Any]):
            finished_event[0] = True

        runner.start_campaign(
            campaign_data=campaign,
            access_token=account["access_token"],
            on_log=on_log,
            on_progress=on_progress,
            on_finished=on_finished,
            auto_export_csv=True
        )

        # Keep CLI process alive while background thread finishes
        import time
        while runner.is_running:
            time.sleep(0.5)

    elif args.command == "export":
        success, path, count = db.export_logs_to_csv(args.output, campaign_id=args.campaign_id)
        if success:
            print(f"Exported {count} logs to: {path}")
        else:
            print(f"Export failed: {path}")

    elif args.command == "test-template":
        print("\n--- Testing Template Engine ---")
        context = {"group_name": "Sample Real Estate Network", "group_id": "987654321"}
        for i in range(3):
            rendered = TemplateEngine.render(args.template, context=context)
            print(f"Sample #{i+1}:\n{rendered}\n")
    else:
        parser.print_help()


if __name__ == "__main__":
    main()

"""
Database Manager for Facebook Group Campaign Manager
Handles SQLite schema creation, migrations, and CRUD operations for:
- Accounts (API Access Tokens)
- Extracted / Managed Groups
- Campaigns & Target Lists
- Detailed Post Execution Logs & Analytics
"""

import sqlite3
import csv
import os
from datetime import datetime
from typing import List, Dict, Any, Optional, Tuple


class DatabaseManager:
    """Manages the local SQLite database for the Campaign Manager."""

    def __init__(self, db_path: str = "campaign_manager.db"):
        self.db_path = db_path
        self._init_db()

    def _get_connection(self) -> sqlite3.Connection:
        """Returns a configured SQLite connection with row factory."""
        conn = sqlite3.connect(self.db_path)
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA foreign_keys = ON;")
        return conn

    def _init_db(self) -> None:
        """Initializes tables and indexes."""
        with self._get_connection() as conn:
            cursor = conn.cursor()

            # Accounts / Tokens table
            cursor.execute("""
                CREATE TABLE IF NOT EXISTS accounts (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    name TEXT NOT NULL,
                    fb_user_id TEXT,
                    access_token TEXT NOT NULL,
                    token_type TEXT DEFAULT 'User Token',
                    expires_at TEXT,
                    created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
                );
            """)

            # Facebook Groups table
            cursor.execute("""
                CREATE TABLE IF NOT EXISTS groups (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    account_id INTEGER NOT NULL,
                    group_id TEXT NOT NULL,
                    group_name TEXT NOT NULL,
                    privacy TEXT DEFAULT 'UNKNOWN',
                    member_count INTEGER DEFAULT 0,
                    administrator BOOLEAN DEFAULT 0,
                    updated_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
                    FOREIGN KEY (account_id) REFERENCES accounts(id) ON DELETE CASCADE,
                    UNIQUE(account_id, group_id)
                );
            """)

            # Campaigns table
            cursor.execute("""
                CREATE TABLE IF NOT EXISTS campaigns (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    name TEXT UNIQUE NOT NULL,
                    account_id INTEGER,
                    template_text TEXT NOT NULL,
                    media_type TEXT DEFAULT 'text', -- 'text', 'image', 'video'
                    media_path TEXT,
                    link_url TEXT,
                    min_delay_sec INTEGER DEFAULT 60,
                    max_delay_sec INTEGER DEFAULT 180,
                    created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
                    updated_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
                    FOREIGN KEY (account_id) REFERENCES accounts(id) ON DELETE SET NULL
                );
            """)

            # Target Groups for Campaigns table (Many-to-Many)
            cursor.execute("""
                CREATE TABLE IF NOT EXISTS campaign_targets (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    campaign_id INTEGER NOT NULL,
                    group_id TEXT NOT NULL,
                    group_name TEXT NOT NULL,
                    FOREIGN KEY (campaign_id) REFERENCES campaigns(id) ON DELETE CASCADE,
                    UNIQUE(campaign_id, group_id)
                );
            """)

            # Post Execution Logs table
            cursor.execute("""
                CREATE TABLE IF NOT EXISTS post_logs (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    campaign_id INTEGER,
                    campaign_name TEXT,
                    group_id TEXT NOT NULL,
                    group_name TEXT NOT NULL,
                    status TEXT NOT NULL, -- 'SUCCESS', 'FAILED', 'RATE_LIMITED'
                    response_code INTEGER,
                    fb_post_id TEXT,
                    error_message TEXT,
                    timestamp TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
                    FOREIGN KEY (campaign_id) REFERENCES campaigns(id) ON DELETE SET NULL
                );
            """)

            conn.commit()

    # ==========================================
    # ACCOUNT MANAGEMENT
    # ==========================================

    def add_account(self, name: str, access_token: str, fb_user_id: Optional[str] = None, token_type: str = "User Token", expires_at: Optional[str] = None) -> int:
        """Adds a new Facebook API access token account."""
        with self._get_connection() as conn:
            cursor = conn.cursor()
            cursor.execute(
                """
                INSERT INTO accounts (name, fb_user_id, access_token, token_type, expires_at)
                VALUES (?, ?, ?, ?, ?)
                """,
                (name, fb_user_id, access_token, token_type, expires_at)
            )
            conn.commit()
            return cursor.lastrowid

    def update_account(self, account_id: int, name: str, access_token: str, fb_user_id: Optional[str] = None) -> None:
        """Updates account credentials."""
        with self._get_connection() as conn:
            cursor = conn.cursor()
            cursor.execute(
                """
                UPDATE accounts
                SET name = ?, access_token = ?, fb_user_id = ?
                WHERE id = ?
                """,
                (name, access_token, fb_user_id, account_id)
            )
            conn.commit()

    def get_accounts(self) -> List[Dict[str, Any]]:
        """Returns all registered accounts."""
        with self._get_connection() as conn:
            cursor = conn.cursor()
            cursor.execute("SELECT * FROM accounts ORDER BY id DESC")
            return [dict(row) for row in cursor.fetchall()]

    def get_account(self, account_id: int) -> Optional[Dict[str, Any]]:
        """Fetches a specific account by ID."""
        with self._get_connection() as conn:
            cursor = conn.cursor()
            cursor.execute("SELECT * FROM accounts WHERE id = ?", (account_id,))
            row = cursor.fetchone()
            return dict(row) if row else None

    def delete_account(self, account_id: int) -> None:
        """Deletes an account and cascades its groups/targets."""
        with self._get_connection() as conn:
            cursor = conn.cursor()
            cursor.execute("DELETE FROM accounts WHERE id = ?", (account_id,))
            conn.commit()

    # ==========================================
    # GROUP MANAGEMENT
    # ==========================================

    def sync_groups_for_account(self, account_id: int, groups_list: List[Dict[str, Any]]) -> int:
        """
        Inserts or updates groups fetched from Graph API for an account.
        Returns the count of synced groups.
        """
        now = datetime.now().isoformat()
        with self._get_connection() as conn:
            cursor = conn.cursor()
            synced_count = 0
            for g in groups_list:
                group_id = str(g.get("id"))
                group_name = g.get("name", "Unnamed Group")
                privacy = g.get("privacy", "UNKNOWN")
                member_count = g.get("member_count", 0)
                administrator = 1 if g.get("administrator", False) else 0

                cursor.execute(
                    """
                    INSERT INTO groups (account_id, group_id, group_name, privacy, member_count, administrator, updated_at)
                    VALUES (?, ?, ?, ?, ?, ?, ?)
                    ON CONFLICT(account_id, group_id) DO UPDATE SET
                        group_name = excluded.group_name,
                        privacy = excluded.privacy,
                        member_count = excluded.member_count,
                        administrator = excluded.administrator,
                        updated_at = excluded.updated_at
                    """,
                    (account_id, group_id, group_name, privacy, member_count, administrator, now)
                )
                synced_count += 1
            conn.commit()
            return synced_count

    def get_groups_for_account(self, account_id: int) -> List[Dict[str, Any]]:
        """Returns all synced groups for a specific account."""
        with self._get_connection() as conn:
            cursor = conn.cursor()
            cursor.execute("SELECT * FROM groups WHERE account_id = ? ORDER BY group_name ASC", (account_id,))
            return [dict(row) for row in cursor.fetchall()]

    def delete_group(self, account_id: int, group_id: str) -> None:
        """Deletes a group entry."""
        with self._get_connection() as conn:
            cursor = conn.cursor()
            cursor.execute("DELETE FROM groups WHERE account_id = ? AND group_id = ?", (account_id, group_id))
            conn.commit()

    # ==========================================
    # CAMPAIGN MANAGEMENT
    # ==========================================

    def save_campaign(
        self,
        name: str,
        account_id: Optional[int],
        template_text: str,
        media_type: str = "text",
        media_path: Optional[str] = None,
        link_url: Optional[str] = None,
        min_delay_sec: int = 60,
        max_delay_sec: int = 180,
        target_groups: Optional[List[Dict[str, str]]] = None,
        campaign_id: Optional[int] = None
    ) -> int:
        """Creates a new campaign or updates an existing one along with its target groups."""
        now = datetime.now().isoformat()
        with self._get_connection() as conn:
            cursor = conn.cursor()
            if campaign_id:
                cursor.execute(
                    """
                    UPDATE campaigns
                    SET name = ?, account_id = ?, template_text = ?, media_type = ?,
                        media_path = ?, link_url = ?, min_delay_sec = ?, max_delay_sec = ?, updated_at = ?
                    WHERE id = ?
                    """,
                    (name, account_id, template_text, media_type, media_path, link_url, min_delay_sec, max_delay_sec, now, campaign_id)
                )
                actual_id = campaign_id
            else:
                cursor.execute(
                    """
                    INSERT INTO campaigns (name, account_id, template_text, media_type, media_path, link_url, min_delay_sec, max_delay_sec, created_at, updated_at)
                    VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (name, account_id, template_text, media_type, media_path, link_url, min_delay_sec, max_delay_sec, now, now)
                )
                actual_id = cursor.lastrowid

            # Save target groups if provided
            if target_groups is not None:
                cursor.execute("DELETE FROM campaign_targets WHERE campaign_id = ?", (actual_id,))
                for group in target_groups:
                    cursor.execute(
                        """
                        INSERT INTO campaign_targets (campaign_id, group_id, group_name)
                        VALUES (?, ?, ?)
                        """,
                        (actual_id, str(group["group_id"]), group.get("group_name", "Target Group"))
                    )

            conn.commit()
            return actual_id

    def get_campaigns(self) -> List[Dict[str, Any]]:
        """Returns all campaigns with account metadata."""
        with self._get_connection() as conn:
            cursor = conn.cursor()
            cursor.execute(
                """
                SELECT c.*, a.name as account_name,
                       (SELECT COUNT(*) FROM campaign_targets t WHERE t.campaign_id = c.id) as target_count
                FROM campaigns c
                LEFT JOIN accounts a ON c.account_id = a.id
                ORDER BY c.id DESC
                """
            )
            return [dict(row) for row in cursor.fetchall()]

    def get_campaign(self, campaign_id: int) -> Optional[Dict[str, Any]]:
        """Fetches a specific campaign by ID including target groups."""
        with self._get_connection() as conn:
            cursor = conn.cursor()
            cursor.execute("SELECT * FROM campaigns WHERE id = ?", (campaign_id,))
            row = cursor.fetchone()
            if not row:
                return None
            campaign = dict(row)

            cursor.execute("SELECT group_id, group_name FROM campaign_targets WHERE campaign_id = ?", (campaign_id,))
            campaign["targets"] = [dict(r) for r in cursor.fetchall()]
            return campaign

    def delete_campaign(self, campaign_id: int) -> None:
        """Deletes a campaign and its associated targets."""
        with self._get_connection() as conn:
            cursor = conn.cursor()
            cursor.execute("DELETE FROM campaigns WHERE id = ?", (campaign_id,))
            conn.commit()

    # ==========================================
    # POST LOGS & REPORTING
    # ==========================================

    def log_post_result(
        self,
        campaign_id: Optional[int],
        campaign_name: str,
        group_id: str,
        group_name: str,
        status: str,
        response_code: Optional[int] = None,
        fb_post_id: Optional[str] = None,
        error_message: Optional[str] = None
    ) -> int:
        """Records an execution attempt to the post logs."""
        with self._get_connection() as conn:
            cursor = conn.cursor()
            cursor.execute(
                """
                INSERT INTO post_logs (campaign_id, campaign_name, group_id, group_name, status, response_code, fb_post_id, error_message, timestamp)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    campaign_id,
                    campaign_name,
                    group_id,
                    group_name,
                    status,
                    response_code,
                    fb_post_id,
                    error_message,
                    datetime.now().strftime("%Y-%m-%d %H:%M:%S")
                )
            )
            conn.commit()
            return cursor.lastrowid

    def get_logs(self, campaign_id: Optional[int] = None, limit: int = 200) -> List[Dict[str, Any]]:
        """Fetches recent execution logs."""
        with self._get_connection() as conn:
            cursor = conn.cursor()
            if campaign_id:
                cursor.execute(
                    "SELECT * FROM post_logs WHERE campaign_id = ? ORDER BY id DESC LIMIT ?",
                    (campaign_id, limit)
                )
            else:
                cursor.execute("SELECT * FROM post_logs ORDER BY id DESC LIMIT ?", (limit,))
            return [dict(row) for row in cursor.fetchall()]

    def export_logs_to_csv(self, output_path: str, campaign_id: Optional[int] = None) -> Tuple[bool, str, int]:
        """
        Exports logs to a CSV file.
        Returns (success: bool, filepath_or_error: str, count: int).
        """
        try:
            logs = self.get_logs(campaign_id=campaign_id, limit=50000)
            if not logs:
                return False, "No logs found to export.", 0

            # Ensure parent folder exists
            os.makedirs(os.path.dirname(os.path.abspath(output_path)), exist_ok=True)

            fieldnames = [
                "id",
                "campaign_id",
                "campaign_name",
                "group_id",
                "group_name",
                "status",
                "response_code",
                "fb_post_id",
                "error_message",
                "timestamp"
            ]

            with open(output_path, mode="w", newline="", encoding="utf-8-sig") as csvfile:
                writer = csv.DictWriter(csvfile, fieldnames=fieldnames)
                writer.writeheader()
                for row in logs:
                    writer.writerow(row)

            return True, output_path, len(logs)
        except Exception as e:
            return False, str(e), 0

"""
Facebook Graph API Client
Interacts with the official Facebook Graph API (v19.0+) securely.
Features:
- Token Verification & Identity Resolution (/me)
- Group Extraction with Automatic Pagination (/me/groups)
- Rich Media Post Publishing:
    * Text/Status Feed Post (/group_id/feed)
    * Photo Post with Caption (/group_id/photos)
    * Video Post with Description (/group_id/videos)
- API Rate-Limit Header Inspection (X-App-Usage, X-Business-Use-Case-Usage)
- Detailed Error Classification (Token Expiry, Insufficient Permissions, Rate Limiting)
"""

import os
import json
import requests
from typing import Dict, Any, List, Optional, Tuple


class FacebookGraphAPI:
    """Encapsulates official Facebook Graph API calls."""

    DEFAULT_API_VERSION = "v19.0"
    BASE_URL = "https://graph.facebook.com"

    def __init__(self, access_token: str, api_version: str = DEFAULT_API_VERSION):
        self.access_token = access_token.strip()
        self.api_version = api_version
        self.session = requests.Session()
        self.session.headers.update({
            "User-Agent": "FB-Group-Campaign-Manager/1.0",
            "Accept": "application/json"
        })

    def _build_url(self, endpoint: str) -> str:
        """Constructs an absolute Graph API endpoint URL."""
        endpoint = endpoint.lstrip("/")
        return f"{self.BASE_URL}/{self.api_version}/{endpoint}"

    def _parse_error_response(self, response: requests.Response) -> str:
        """Extracts user-friendly diagnostic messages from Facebook's error JSON."""
        try:
            data = response.json()
            if "error" in data:
                err = data["error"]
                msg = err.get("message", "Unknown Graph API error")
                code = err.get("code", "N/A")
                subcode = err.get("error_subcode", "")
                err_type = err.get("type", "")
                user_title = err.get("error_user_title", "")
                user_msg = err.get("error_user_msg", "")

                details = f"[Code {code}] {msg}"
                if subcode:
                    details += f" (Subcode: {subcode})"
                if user_title or user_msg:
                    details += f" - {user_title}: {user_msg}"
                return details
            return response.text
        except Exception:
            return response.text or f"HTTP Status {response.status_code}"

    # ==========================================
    # AUTHENTICATION & IDENTITY
    # ==========================================

    def validate_token(self) -> Tuple[bool, Dict[str, Any], str]:
        """
        Validates the provided Access Token by querying /me.
        Returns:
            (is_valid: bool, user_data: dict, error_or_info: str)
        """
        url = self._build_url("/me")
        params = {
            "access_token": self.access_token,
            "fields": "id,name,email"
        }
        try:
            resp = self.session.get(url, params=params, timeout=15)
            if resp.status_code == 200:
                data = resp.json()
                return True, data, f"Authenticated as {data.get('name', 'Facebook User')} (ID: {data.get('id')})"
            else:
                err_msg = self._parse_error_response(resp)
                return False, {}, f"Authentication Failed ({resp.status_code}): {err_msg}"
        except requests.RequestException as e:
            return False, {}, f"Network Connection Error: {str(e)}"

    # ==========================================
    # GROUP EXTRACTION
    # ==========================================

    def fetch_groups(self, limit_per_page: int = 100) -> Tuple[bool, List[Dict[str, Any]], str]:
        """
        Fetches all Facebook Groups the authenticated token has permission to access.
        Traverses pagination cursors automatically until all groups are collected.

        Returns:
            (success: bool, groups_list: list, message: str)
        """
        groups: List[Dict[str, Any]] = []
        next_url = self._build_url("/me/groups")
        params: Optional[Dict[str, Any]] = {
            "access_token": self.access_token,
            "fields": "id,name,privacy,member_count,administrator",
            "limit": limit_per_page
        }

        try:
            while next_url:
                resp = self.session.get(next_url, params=params, timeout=25)
                # Subsequent paginated requests already contain full URL with access token
                params = None

                if resp.status_code != 200:
                    err_msg = self._parse_error_response(resp)
                    return False, groups, f"Error fetching groups ({resp.status_code}): {err_msg}"

                data = resp.json()
                page_data = data.get("data", [])
                groups.extend(page_data)

                # Check for next page
                paging = data.get("paging", {})
                next_url = paging.get("next")

            return True, groups, f"Successfully fetched {len(groups)} group(s)."
        except requests.RequestException as e:
            return False, groups, f"Network Error during group fetch: {str(e)}"

    # ==========================================
    # POST PUBLISHING METHODS
    # ==========================================

    def publish_text_post(self, group_id: str, message: str, link: Optional[str] = None) -> Tuple[bool, int, Optional[str], str]:
        """
        Publishes a standard text/link post to a Facebook Group.
        Endpoint: POST /{group_id}/feed
        """
        url = self._build_url(f"/{group_id}/feed")
        payload: Dict[str, Any] = {
            "access_token": self.access_token,
            "message": message
        }
        if link:
            payload["link"] = link

        return self._send_post_request(url, data=payload)

    def publish_photo_post(self, group_id: str, caption: str, image_path: str) -> Tuple[bool, int, Optional[str], str]:
        """
        Publishes a photo post with caption to a Facebook Group.
        Endpoint: POST /{group_id}/photos
        """
        if not os.path.exists(image_path):
            return False, 400, None, f"Image file not found at path: {image_path}"

        url = self._build_url(f"/{group_id}/photos")
        data = {
            "access_token": self.access_token,
            "caption": caption
        }

        try:
            with open(image_path, "rb") as img_file:
                files = {
                    "source": (os.path.basename(image_path), img_file)
                }
                resp = self.session.post(url, data=data, files=files, timeout=60)
                return self._handle_publish_response(resp)
        except requests.RequestException as e:
            return False, 0, None, f"Network error during photo upload: {str(e)}"
        except Exception as e:
            return False, 500, None, f"File read error: {str(e)}"

    def publish_video_post(self, group_id: str, description: str, video_path: str, title: Optional[str] = None) -> Tuple[bool, int, Optional[str], str]:
        """
        Publishes a video post with description to a Facebook Group.
        Endpoint: POST /{group_id}/videos
        """
        if not os.path.exists(video_path):
            return False, 400, None, f"Video file not found at path: {video_path}"

        url = self._build_url(f"/{group_id}/videos")
        data: Dict[str, Any] = {
            "access_token": self.access_token,
            "description": description
        }
        if title:
            data["title"] = title

        try:
            with open(video_path, "rb") as vid_file:
                files = {
                    "source": (os.path.basename(video_path), vid_file)
                }
                resp = self.session.post(url, data=data, files=files, timeout=120)
                return self._handle_publish_response(resp)
        except requests.RequestException as e:
            return False, 0, None, f"Network error during video upload: {str(e)}"
        except Exception as e:
            return False, 500, None, f"File read error: {str(e)}"

    def _send_post_request(self, url: str, data: Dict[str, Any]) -> Tuple[bool, int, Optional[str], str]:
        """Helper to send POST payload and return standardized tuple."""
        try:
            resp = self.session.post(url, data=data, timeout=30)
            return self._handle_publish_response(resp)
        except requests.RequestException as e:
            return False, 0, None, f"Network Error: {str(e)}"

    def _handle_publish_response(self, resp: requests.Response) -> Tuple[bool, int, Optional[str], str]:
        """Evaluates Graph API response and rate limit headers."""
        status_code = resp.status_code
        
        # Log rate limit warnings if header is populated
        app_usage = resp.headers.get("X-App-Usage")
        if app_usage:
            try:
                usage_json = json.loads(app_usage)
                call_count = usage_json.get("call_count", 0)
                total_cputime = usage_json.get("total_cputime", 0)
                if call_count > 80 or total_cputime > 80:
                    print(f"[RATE LIMIT WARNING] High Facebook App Usage: {app_usage}")
            except Exception:
                pass

        if status_code in (200, 201):
            try:
                res_data = resp.json()
                post_id = res_data.get("id") or res_data.get("post_id")
                return True, status_code, str(post_id), "Post published successfully."
            except Exception:
                return True, status_code, None, "Success (non-JSON response)."
        else:
            err_msg = self._parse_error_response(resp)
            return False, status_code, None, err_msg

"""
Modern Graphical User Interface for Facebook Group Campaign Manager
Built with Tkinter and ttk with full support for:
- Account Token Management & Live Graph API Verification
- Group Exploration & API Syncing
- Campaign Builder with Dynamic Template Helpers & Live Preview
- Background Campaign Execution with Real-time Logs & Rate Limits
- Analytics, Post History & CSV Export
"""

import os
import subprocess
import tkinter as tk
from tkinter import ttk, messagebox, filedialog
from typing import Dict, Any, List, Optional

from database import DatabaseManager
from graph_api import FacebookGraphAPI
from template_engine import TemplateEngine
from campaign_runner import CampaignRunner


class CampaignManagerGUI:
    """Main Desktop UI for managing Facebook Group campaigns."""

    def __init__(self, root: tk.Tk):
        self.root = root
        self.root.title("Facebook Group Campaign Manager (Official Graph API)")
        self.root.geometry("1100x750")
        self.root.minsize(950, 650)

        # Apply modern ttk theme
        self.style = ttk.Style()
        try:
            self.style.theme_use("clam")
        except Exception:
            pass

        # Configure colors and styles
        self._configure_styles()

        # Core engines
        self.db = DatabaseManager()
        self.runner = CampaignRunner(self.db)

        # State cache
        self.accounts: List[Dict[str, Any]] = []
        self.current_groups: List[Dict[str, Any]] = []
        self.campaigns: List[Dict[str, Any]] = []
        self.selected_campaign_id: Optional[int] = None
        self.last_exported_csv: Optional[str] = None

        # Build UI layout
        self._create_header()
        self._create_tabs()
        self._load_initial_data()

    def _configure_styles(self):
        """Sets up custom fonts and ttk widget styling."""
        self.bg_dark = "#1E293B"
        self.primary_color = "#1877F2" # Facebook Blue
        self.accent_color = "#10B981"  # Emerald Green
        self.danger_color = "#EF4444"  # Red
        self.font_main = ("Segoe UI", 10)
        self.font_bold = ("Segoe UI", 10, "bold")
        self.font_header = ("Segoe UI", 13, "bold")

        self.style.configure(".", font=self.font_main)
        self.style.configure("Header.TLabel", font=self.font_header, foreground="#0F172A")
        self.style.configure("Subheader.TLabel", font=self.font_bold, foreground="#334155")
        self.style.configure("Accent.TButton", font=self.font_bold, background=self.primary_color, foreground="white")
        self.style.configure("Success.TButton", font=self.font_bold, background=self.accent_color, foreground="white")
        self.style.configure("Treeview.Heading", font=self.font_bold)
        self.style.configure("Treeview", rowheight=26)

    def _create_header(self):
        """Top banner showing title and quick status."""
        header_frame = tk.Frame(self.root, bg="#0F172A", height=60)
        header_frame.pack(fill=tk.X, side=tk.TOP)

        title_lbl = tk.Label(
            header_frame,
            text="🚀 Facebook Group Campaign Manager",
            font=("Segoe UI", 15, "bold"),
            bg="#0F172A",
            fg="#F8FAFC"
        )
        title_lbl.pack(side=tk.LEFT, padx=20, pady=15)

        subtitle_lbl = tk.Label(
            header_frame,
            text="Official Graph API v19.0 • Rate-Limited • Spintax & Rich Media",
            font=("Segoe UI", 9),
            bg="#0F172A",
            fg="#94A3B8"
        )
        subtitle_lbl.pack(side=tk.RIGHT, padx=20, pady=15)

    def _create_tabs(self):
        """Constructs tab navigation for different modules."""
        self.notebook = ttk.Notebook(self.root)
        self.notebook.pack(fill=tk.BOTH, expand=True, padx=10, pady=10)

        # Tab Frames
        self.tab_accounts = ttk.Frame(self.notebook, padding=10)
        self.tab_groups = ttk.Frame(self.notebook, padding=10)
        self.tab_builder = ttk.Frame(self.notebook, padding=10)
        self.tab_runner = ttk.Frame(self.notebook, padding=10)
        self.tab_analytics = ttk.Frame(self.notebook, padding=10)

        self.notebook.add(self.tab_accounts, text="  1. Accounts & API Tokens  ")
        self.notebook.add(self.tab_groups, text="  2. Groups & Targets  ")
        self.notebook.add(self.tab_builder, text="  3. Campaign Builder  ")
        self.notebook.add(self.tab_runner, text="  4. Live Execution  ")
        self.notebook.add(self.tab_analytics, text="  5. Analytics & Reports  ")

        # Initialize sub-views
        self._build_accounts_tab()
        self._build_groups_tab()
        self._build_builder_tab()
        self._build_runner_tab()
        self._build_analytics_tab()

    # =========================================================================
    # TAB 1: ACCOUNTS & API TOKENS
    # =========================================================================

    def _build_accounts_tab(self):
        # Left Panel: Add Account Form
        left_frame = ttk.LabelFrame(self.tab_accounts, text="Add New Facebook API Token", padding=15)
        left_frame.pack(side=tk.LEFT, fill=tk.Y, padx=5, pady=5)

        ttk.Label(left_frame, text="Account / Profile Name:").pack(anchor=tk.W, pady=(0, 2))
        self.acc_name_var = tk.StringVar()
        ttk.Entry(left_frame, textvariable=self.acc_name_var, width=35).pack(fill=tk.X, pady=(0, 10))

        ttk.Label(left_frame, text="Facebook Graph API Access Token:").pack(anchor=tk.W, pady=(0, 2))
        self.acc_token_txt = tk.Text(left_frame, height=7, width=35, wrap=tk.CHAR, font=("Consolas", 9))
        self.acc_token_txt.pack(fill=tk.X, pady=(0, 10))

        btn_row = ttk.Frame(left_frame)
        btn_row.pack(fill=tk.X, pady=5)
        ttk.Button(btn_row, text="Verify Token", command=self._verify_token_input).pack(side=tk.LEFT, fill=tk.X, expand=True, padx=(0, 5))
        ttk.Button(btn_row, text="Save Account", command=self._save_account, style="Accent.TButton").pack(side=tk.RIGHT, fill=tk.X, expand=True)

        self.acc_status_lbl = ttk.Label(left_frame, text="Status: Ready", wraplength=260, foreground="#64748B")
        self.acc_status_lbl.pack(fill=tk.X, pady=(15, 0))

        # Right Panel: Saved Accounts Table
        right_frame = ttk.LabelFrame(self.tab_accounts, text="Saved Accounts", padding=10)
        right_frame.pack(side=tk.RIGHT, fill=tk.BOTH, expand=True, padx=5, pady=5)

        cols = ("id", "name", "fb_user_id", "created_at")
        self.acc_tree = ttk.Treeview(right_frame, columns=cols, show="headings", selectmode="browse")
        self.acc_tree.heading("id", text="ID")
        self.acc_tree.heading("name", text="Account Name")
        self.acc_tree.heading("fb_user_id", text="FB User ID")
        self.acc_tree.heading("created_at", text="Registered On")

        self.acc_tree.column("id", width=40, anchor=tk.CENTER)
        self.acc_tree.column("name", width=160)
        self.acc_tree.column("fb_user_id", width=130)
        self.acc_tree.column("created_at", width=140)

        scrollbar = ttk.Scrollbar(right_frame, orient=tk.VERTICAL, command=self.acc_tree.yview)
        self.acc_tree.configure(yscroll=scrollbar.set)
        self.acc_tree.pack(side=tk.LEFT, fill=tk.BOTH, expand=True)
        scrollbar.pack(side=tk.RIGHT, fill=tk.Y)

        btn_bar = ttk.Frame(self.tab_accounts)
        btn_bar.pack(side=tk.BOTTOM, fill=tk.X, pady=5)
        ttk.Button(right_frame, text="Delete Selected Account", command=self._delete_account).pack(anchor=tk.E, pady=(10, 0))

    def _verify_token_input(self):
        token = self.acc_token_txt.get("1.0", tk.END).strip()
        if not token:
            messagebox.showwarning("Warning", "Please paste an Access Token first.")
            return

        self.acc_status_lbl.config(text="Verifying with Facebook Graph API...", foreground="#0284C7")
        self.root.update_idletasks()

        api = FacebookGraphAPI(token)
        is_valid, user_data, msg = api.validate_token()
        if is_valid:
            user_name = user_data.get("name", "Facebook User")
            user_id = user_data.get("id", "N/A")
            if not self.acc_name_var.get().strip():
                self.acc_name_var.set(user_name)
            self.acc_status_lbl.config(text=f"✅ Valid: {user_name} (ID: {user_id})", foreground="#16A34A")
            messagebox.showinfo("Token Verified", f"Authentication Successful!\n\nUser: {user_name}\nID: {user_id}")
        else:
            self.acc_status_lbl.config(text=f"❌ Invalid: {msg}", foreground="#DC2626")
            messagebox.showerror("Verification Failed", msg)

    def _save_account(self):
        name = self.acc_name_var.get().strip()
        token = self.acc_token_txt.get("1.0", tk.END).strip()

        if not name or not token:
            messagebox.showwarning("Warning", "Please provide both an Account Name and Access Token.")
            return

        api = FacebookGraphAPI(token)
        is_valid, user_data, msg = api.validate_token()
        fb_user_id = user_data.get("id") if is_valid else None

        self.db.add_account(name=name, access_token=token, fb_user_id=fb_user_id)
        self.acc_name_var.set("")
        self.acc_token_txt.delete("1.0", tk.END)
        self.acc_status_lbl.config(text="✅ Account saved successfully.", foreground="#16A34A")
        self._refresh_accounts()
        messagebox.showinfo("Success", f"Account '{name}' added successfully!")

    def _delete_account(self):
        selected = self.acc_tree.selection()
        if not selected:
            messagebox.showwarning("Warning", "Please select an account to delete.")
            return
        item = self.acc_tree.item(selected[0])
        acc_id = item["values"][0]
        acc_name = item["values"][1]

        if messagebox.askyesno("Confirm Delete", f"Delete account '{acc_name}' and all associated group data?"):
            self.db.delete_account(acc_id)
            self._refresh_accounts()

    def _refresh_accounts(self):
        self.accounts = self.db.get_accounts()
        # Refresh treeview
        for item in self.acc_tree.get_children():
            self.acc_tree.delete(item)
        for acc in self.accounts:
            self.acc_tree.insert("", tk.END, values=(acc["id"], acc["name"], acc.get("fb_user_id") or "N/A", acc["created_at"]))

        # Refresh dropdowns in other tabs
        acc_names = [f"{a['id']} - {a['name']}" for a in self.accounts]
        self.groups_acc_combo["values"] = acc_names
        self.builder_acc_combo["values"] = acc_names
        self.runner_campaign_combo["values"] = [f"{c['id']} - {c['name']}" for c in self.db.get_campaigns()]

        if acc_names and not self.groups_acc_var.get():
            self.groups_acc_combo.current(0)
            self.builder_acc_combo.current(0)
            self._on_groups_account_selected()

    # =========================================================================
    # TAB 2: GROUPS & TARGETS
    # =========================================================================

    def _build_groups_tab(self):
        # Top Controls Bar
        top_bar = ttk.Frame(self.tab_groups)
        top_bar.pack(fill=tk.X, pady=(0, 10))

        ttk.Label(top_bar, text="Select Account:").pack(side=tk.LEFT, padx=(0, 5))
        self.groups_acc_var = tk.StringVar()
        self.groups_acc_combo = ttk.Combobox(top_bar, textvariable=self.groups_acc_var, state="readonly", width=30)
        self.groups_acc_combo.pack(side=tk.LEFT, padx=(0, 15))
        self.groups_acc_combo.bind("<<ComboboxSelected>>", lambda e: self._on_groups_account_selected())

        ttk.Button(top_bar, text="🔄 Fetch / Sync Groups via API", command=self._sync_groups_api, style="Accent.TButton").pack(side=tk.LEFT, padx=5)

        ttk.Label(top_bar, text="Filter:").pack(side=tk.LEFT, padx=(15, 5))
        self.group_search_var = tk.StringVar()
        self.group_search_var.trace_add("write", lambda *args: self._filter_groups_table())
        ttk.Entry(top_bar, textvariable=self.group_search_var, width=20).pack(side=tk.LEFT)

        # Groups Treeview Table
        table_frame = ttk.Frame(self.tab_groups)
        table_frame.pack(fill=tk.BOTH, expand=True)

        cols = ("group_id", "group_name", "privacy", "member_count", "admin")
        self.groups_tree = ttk.Treeview(table_frame, columns=cols, show="headings", selectmode="extended")
        self.groups_tree.heading("group_id", text="Group ID")
        self.groups_tree.heading("group_name", text="Group Name")
        self.groups_tree.heading("privacy", text="Privacy")
        self.groups_tree.heading("member_count", text="Members")
        self.groups_tree.heading("admin", text="Admin")

        self.groups_tree.column("group_id", width=140)
        self.groups_tree.column("group_name", width=350)
        self.groups_tree.column("privacy", width=100, anchor=tk.CENTER)
        self.groups_tree.column("member_count", width=100, anchor=tk.CENTER)
        self.groups_tree.column("admin", width=80, anchor=tk.CENTER)

        scrollbar = ttk.Scrollbar(table_frame, orient=tk.VERTICAL, command=self.groups_tree.yview)
        self.groups_tree.configure(yscroll=scrollbar.set)
        self.groups_tree.pack(side=tk.LEFT, fill=tk.BOTH, expand=True)
        scrollbar.pack(side=tk.RIGHT, fill=tk.Y)

        # Bottom Info Bar
        self.groups_count_lbl = ttk.Label(self.tab_groups, text="Total Groups: 0", font=self.font_bold)
        self.groups_count_lbl.pack(anchor=tk.W, pady=(5, 0))

    def _get_selected_account_id(self, combo_var: tk.StringVar) -> Optional[int]:
        val = combo_var.get()
        if not val:
            return None
        try:
            return int(val.split(" - ")[0])
        except Exception:
            return None

    def _on_groups_account_selected(self):
        acc_id = self._get_selected_account_id(self.groups_acc_var)
        if not acc_id:
            return
        self.current_groups = self.db.get_groups_for_account(acc_id)
        self._populate_groups_table(self.current_groups)

    def _populate_groups_table(self, groups: List[Dict[str, Any]]):
        for item in self.groups_tree.get_children():
            self.groups_tree.delete(item)
        for g in groups:
            self.groups_tree.insert(
                "",
                tk.END,
                values=(
                    g["group_id"],
                    g["group_name"],
                    g.get("privacy", "N/A"),
                    g.get("member_count", 0),
                    "Yes" if g.get("administrator") else "No"
                )
            )
        self.groups_count_lbl.config(text=f"Total Groups: {len(groups)}")

    def _filter_groups_table(self):
        query = self.group_search_var.get().strip().lower()
        if not query:
            self._populate_groups_table(self.current_groups)
            return
        filtered = [g for g in self.current_groups if query in g["group_name"].lower() or query in str(g["group_id"])]
        self._populate_groups_table(filtered)

    def _sync_groups_api(self):
        acc_id = self._get_selected_account_id(self.groups_acc_var)
        if not acc_id:
            messagebox.showwarning("Warning", "Please select an account first.")
            return

        account = self.db.get_account(acc_id)
        if not account:
            return

        api = FacebookGraphAPI(account["access_token"])
        self.root.config(cursor="watch")
        self.root.update_idletasks()

        success, groups_data, msg = api.fetch_groups()
        self.root.config(cursor="")

        if success:
            synced_count = self.db.sync_groups_for_account(acc_id, groups_data)
            self._on_groups_account_selected()
            self._refresh_builder_target_groups()
            messagebox.showinfo("Groups Synced", f"Successfully synced {synced_count} group(s) from Facebook Graph API!")
        else:
            messagebox.showerror("Sync Failed", f"Failed to fetch groups:\n\n{msg}")

    # =========================================================================
    # TAB 3: CAMPAIGN BUILDER
    # =========================================================================

    def _build_builder_tab(self):
        # Split into Left (Setup) and Right (Target Selection & Live Preview)
        left_pane = ttk.Frame(self.tab_builder)
        left_pane.pack(side=tk.LEFT, fill=tk.BOTH, expand=True, padx=(0, 10))

        right_pane = ttk.Frame(self.tab_builder)
        right_pane.pack(side=tk.RIGHT, fill=tk.BOTH, expand=True)

        # Left: Campaign Config Form
        cfg_frame = ttk.LabelFrame(left_pane, text="Campaign Configuration", padding=10)
        cfg_frame.pack(fill=tk.BOTH, expand=True)

        # Campaign Name & Account Selector
        row1 = ttk.Frame(cfg_frame)
        row1.pack(fill=tk.X, pady=(0, 10))

        ttk.Label(row1, text="Campaign Name:").grid(row=0, column=0, sticky=tk.W, padx=(0, 5))
        self.camp_name_var = tk.StringVar()
        ttk.Entry(row1, textvariable=self.camp_name_var, width=25).grid(row=0, column=1, sticky=tk.EW, padx=(0, 10))

        ttk.Label(row1, text="Posting Account:").grid(row=0, column=2, sticky=tk.W, padx=(0, 5))
        self.builder_acc_var = tk.StringVar()
        self.builder_acc_combo = ttk.Combobox(row1, textvariable=self.builder_acc_var, state="readonly", width=22)
        self.builder_acc_combo.grid(row=0, column=3, sticky=tk.EW)
        self.builder_acc_combo.bind("<<ComboboxSelected>>", lambda e: self._refresh_builder_target_groups())

        # Template Text Area
        ttk.Label(cfg_frame, text="Post Message Template (Supports Spintax & Tokens):", font=self.font_bold).pack(anchor=tk.W, pady=(5, 2))
        self.camp_template_txt = tk.Text(cfg_frame, height=6, wrap=tk.WORD, font=("Segoe UI", 10))
        self.camp_template_txt.pack(fill=tk.BOTH, expand=True, pady=(0, 5))

        # Dynamic Variable Helper Buttons
        var_bar = ttk.Frame(cfg_frame)
        var_bar.pack(fill=tk.X, pady=(0, 10))
        ttk.Label(var_bar, text="Insert Variable:").pack(side=tk.LEFT, padx=(0, 5))

        tokens = [
            ("[GROUP_NAME]", "[GROUP_NAME]"),
            ("[DATE]", "[DATE]"),
            ("[TIME]", "[TIME]"),
            ("[RANDOM_NUMBER]", "[RANDOM_NUMBER]"),
            ("Spintax {A|B}", "{Hello|Hey|Hi}")
        ]
        for label, snippet in tokens:
            ttk.Button(var_bar, text=label, command=lambda s=snippet: self._insert_template_snippet(s)).pack(side=tk.LEFT, padx=2)

        # Media Attachments
        media_frame = ttk.LabelFrame(cfg_frame, text="Media & Link Attachment", padding=10)
        media_frame.pack(fill=tk.X, pady=(0, 10))

        self.media_type_var = tk.StringVar(value="text")
        type_row = ttk.Frame(media_frame)
        type_row.pack(fill=tk.X, pady=(0, 5))
        ttk.Radiobutton(type_row, text="Text Only", variable=self.media_type_var, value="text", command=self._toggle_media_fields).pack(side=tk.LEFT, padx=(0, 15))
        ttk.Radiobutton(type_row, text="Photo / Image", variable=self.media_type_var, value="image", command=self._toggle_media_fields).pack(side=tk.LEFT, padx=(0, 15))
        ttk.Radiobutton(type_row, text="Video", variable=self.media_type_var, value="video", command=self._toggle_media_fields).pack(side=tk.LEFT)

        # Media file picker
        self.media_file_frame = ttk.Frame(media_frame)
        self.media_file_frame.pack(fill=tk.X, pady=2)
        ttk.Label(self.media_file_frame, text="File Path:").pack(side=tk.LEFT, padx=(0, 5))
        self.media_path_var = tk.StringVar()
        ttk.Entry(self.media_file_frame, textvariable=self.media_path_var).pack(side=tk.LEFT, fill=tk.X, expand=True, padx=(0, 5))
        ttk.Button(self.media_file_frame, text="Browse...", command=self._browse_media_file).pack(side=tk.RIGHT)

        # Link URL input
        self.link_frame = ttk.Frame(media_frame)
        self.link_frame.pack(fill=tk.X, pady=2)
        ttk.Label(self.link_frame, text="Link URL (Optional):").pack(side=tk.LEFT, padx=(0, 5))
        self.link_url_var = tk.StringVar()
        ttk.Entry(self.link_frame, textvariable=self.link_url_var).pack(side=tk.LEFT, fill=tk.X, expand=True)

        # Scheduling & Delay Rules
        sched_frame = ttk.LabelFrame(cfg_frame, text="Rate Limiting Delays (Seconds between requests)", padding=10)
        sched_frame.pack(fill=tk.X, pady=(0, 10))

        ttk.Label(sched_frame, text="Min Delay (s):").grid(row=0, column=0, sticky=tk.W, padx=5)
        self.min_delay_var = tk.IntVar(value=60)
        ttk.Spinbox(sched_frame, from_=5, to=3600, textvariable=self.min_delay_var, width=8).grid(row=0, column=1, padx=5)

        ttk.Label(sched_frame, text="Max Delay (s):").grid(row=0, column=2, sticky=tk.W, padx=(20, 5))
        self.max_delay_var = tk.IntVar(value=180)
        ttk.Spinbox(sched_frame, from_=5, to=3600, textvariable=self.max_delay_var, width=8).grid(row=0, column=3, padx=5)

        # Action Buttons
        act_row = ttk.Frame(cfg_frame)
        act_row.pack(fill=tk.X, pady=(5, 0))
        ttk.Button(act_row, text="💾 Save Campaign", command=self._save_campaign, style="Success.TButton").pack(side=tk.LEFT, padx=(0, 10))
        ttk.Button(act_row, text="🗑️ Delete Campaign", command=self._delete_campaign).pack(side=tk.LEFT)
        ttk.Button(act_row, text="Clear Form", command=self._clear_builder_form).pack(side=tk.RIGHT)

        # Right: Target Groups Selection & Preview
        targets_frame = ttk.LabelFrame(right_pane, text="Select Target Groups for this Campaign", padding=10)
        targets_frame.pack(fill=tk.BOTH, expand=True, pady=(0, 10))

        t_btn_bar = ttk.Frame(targets_frame)
        t_btn_bar.pack(fill=tk.X, pady=(0, 5))
        ttk.Button(t_btn_bar, text="Select All", command=self._select_all_targets).pack(side=tk.LEFT, padx=(0, 5))
        ttk.Button(t_btn_bar, text="Deselect All", command=self._deselect_all_targets).pack(side=tk.LEFT)

        # Targets listbox with checkboxes simulation
        self.targets_listbox = tk.Listbox(targets_frame, selectmode=tk.MULTIPLE, font=("Segoe UI", 9))
        t_scroll = ttk.Scrollbar(targets_frame, orient=tk.VERTICAL, command=self.targets_listbox.yview)
        self.targets_listbox.configure(yscrollcommand=t_scroll.set)
        self.targets_listbox.pack(side=tk.LEFT, fill=tk.BOTH, expand=True)
        t_scroll.pack(side=tk.RIGHT, fill=tk.Y)

        # Live Preview Pane
        preview_frame = ttk.LabelFrame(right_pane, text="Dynamic Post Live Preview", padding=10)
        preview_frame.pack(fill=tk.BOTH, expand=True)

        ttk.Button(preview_frame, text="⚡ Generate Random Sample Preview", command=self._generate_live_preview).pack(anchor=tk.E, pady=(0, 5))
        self.preview_txt = tk.Text(preview_frame, height=5, wrap=tk.WORD, font=("Segoe UI", 9), bg="#F1F5F9")
        self.preview_txt.pack(fill=tk.BOTH, expand=True)

    def _insert_template_snippet(self, snippet: str):
        self.camp_template_txt.insert(tk.INSERT, snippet)

    def _toggle_media_fields(self):
        mtype = self.media_type_var.get()
        if mtype == "text":
            self.media_path_var.set("")

    def _browse_media_file(self):
        mtype = self.media_type_var.get()
        filetypes = [("Image files", "*.jpg;*.jpeg;*.png;*.gif")] if mtype == "image" else [("Video files", "*.mp4;*.mov;*.avi")]
        path = filedialog.askopenfilename(filetypes=filetypes)
        if path:
            self.media_path_var.set(path)

    def _refresh_builder_target_groups(self):
        acc_id = self._get_selected_account_id(self.builder_acc_var)
        self.targets_listbox.delete(0, tk.END)
        if not acc_id:
            return
        groups = self.db.get_groups_for_account(acc_id)
        for g in groups:
            self.targets_listbox.insert(tk.END, f"{g['group_name']} (ID: {g['group_id']})")

    def _select_all_targets(self):
        self.targets_listbox.select_set(0, tk.END)

    def _deselect_all_targets(self):
        self.targets_listbox.selection_clear(0, tk.END)

    def _generate_live_preview(self):
        template = self.camp_template_txt.get("1.0", tk.END).strip()
        if not template:
            messagebox.showinfo("Preview", "Template is empty.")
            return

        sample_group = "Sample Community Group"
        selected_indices = self.targets_listbox.curselection()
        if selected_indices:
            full_item = self.targets_listbox.get(selected_indices[0])
            sample_group = full_item.split(" (ID:")[0]

        rendered = TemplateEngine.render(template, context={"group_name": sample_group, "group_id": "123456789"})
        self.preview_txt.delete("1.0", tk.END)
        self.preview_txt.insert(tk.END, rendered)

    def _save_campaign(self):
        name = self.camp_name_var.get().strip()
        acc_id = self._get_selected_account_id(self.builder_acc_var)
        template = self.camp_template_txt.get("1.0", tk.END).strip()
        media_type = self.media_type_var.get()
        media_path = self.media_path_var.get().strip() or None
        link_url = self.link_url_var.get().strip() or None
        min_d = self.min_delay_var.get()
        max_d = self.max_delay_var.get()

        if not name:
            messagebox.showwarning("Warning", "Please enter a Campaign Name.")
            return
        if not template:
            messagebox.showwarning("Warning", "Post template message cannot be empty.")
            return
        if min_d > max_d:
            messagebox.showwarning("Warning", "Min delay cannot exceed Max delay.")
            return

        # Collect selected target groups
        selected_targets: List[Dict[str, str]] = []
        selected_indices = self.targets_listbox.curselection()
        if not selected_indices:
            messagebox.showwarning("Warning", "Please select at least one target group.")
            return

        acc_groups = self.db.get_groups_for_account(acc_id) if acc_id else []
        for idx in selected_indices:
            if idx < len(acc_groups):
                g = acc_groups[idx]
                selected_targets.append({"group_id": g["group_id"], "group_name": g["group_name"]})

        camp_id = self.db.save_campaign(
            name=name,
            account_id=acc_id,
            template_text=template,
            media_type=media_type,
            media_path=media_path,
            link_url=link_url,
            min_delay_sec=min_d,
            max_delay_sec=max_d,
            target_groups=selected_targets,
            campaign_id=self.selected_campaign_id
        )

        messagebox.showinfo("Saved", f"Campaign '{name}' saved successfully with {len(selected_targets)} targets!")
        self._load_campaigns_dropdown()

    def _delete_campaign(self):
        if not self.selected_campaign_id:
            messagebox.showwarning("Warning", "No saved campaign is currently loaded to delete.")
            return
        if messagebox.askyesno("Delete Campaign", "Are you sure you want to delete this campaign?"):
            self.db.delete_campaign(self.selected_campaign_id)
            self._clear_builder_form()
            self._load_campaigns_dropdown()

    def _clear_builder_form(self):
        self.selected_campaign_id = None
        self.camp_name_var.set("")
        self.camp_template_txt.delete("1.0", tk.END)
        self.media_type_var.set("text")
        self.media_path_var.set("")
        self.link_url_var.set("")
        self.min_delay_var.set(60)
        self.max_delay_var.set(180)
        self.preview_txt.delete("1.0", tk.END)
        self._deselect_all_targets()

    # =========================================================================
    # TAB 4: LIVE CAMPAIGN RUNNER
    # =========================================================================

    def _build_runner_tab(self):
        # Top Controls
        top_frame = ttk.LabelFrame(self.tab_runner, text="Launch Campaign", padding=10)
        top_frame.pack(fill=tk.X, pady=(0, 10))

        ttk.Label(top_frame, text="Select Campaign to Run:").pack(side=tk.LEFT, padx=(0, 5))
        self.runner_campaign_var = tk.StringVar()
        self.runner_campaign_combo = ttk.Combobox(top_frame, textvariable=self.runner_campaign_var, state="readonly", width=35)
        self.runner_campaign_combo.pack(side=tk.LEFT, padx=(0, 15))

        self.btn_run = ttk.Button(top_frame, text="▶ Start Campaign", command=self._start_campaign_run, style="Success.TButton")
        self.btn_run.pack(side=tk.LEFT, padx=5)

        self.btn_pause = ttk.Button(top_frame, text="⏸ Pause", command=self._toggle_pause, state=tk.DISABLED)
        self.btn_pause.pack(side=tk.LEFT, padx=5)

        self.btn_stop = ttk.Button(top_frame, text="⏹ Stop", command=self._stop_campaign_run, state=tk.DISABLED)
        self.btn_stop.pack(side=tk.LEFT, padx=5)

        self.btn_open_csv = ttk.Button(top_frame, text="📄 Open Report CSV", command=self._open_latest_csv, state=tk.DISABLED)
        self.btn_open_csv.pack(side=tk.RIGHT, padx=5)

        # Progress Section
        prog_frame = ttk.Frame(self.tab_runner)
        prog_frame.pack(fill=tk.X, pady=(0, 10))

        self.progress_lbl = ttk.Label(prog_frame, text="Status: Idle", font=self.font_bold)
        self.progress_lbl.pack(anchor=tk.W, pady=(0, 2))

        self.progress_bar = ttk.Progressbar(prog_frame, orient=tk.HORIZONTAL, mode="determinate")
        self.progress_bar.pack(fill=tk.X)

        # Real-time Console Logs
        log_frame = ttk.LabelFrame(self.tab_runner, text="Live Execution Console", padding=10)
        log_frame.pack(fill=tk.BOTH, expand=True)

        self.log_txt = tk.Text(log_frame, bg="#0F172A", fg="#F8FAFC", font=("Consolas", 10), wrap=tk.WORD)
        log_scroll = ttk.Scrollbar(log_frame, orient=tk.VERTICAL, command=self.log_txt.yview)
        self.log_txt.configure(yscrollcommand=log_scroll.set)
        self.log_txt.pack(side=tk.LEFT, fill=tk.BOTH, expand=True)
        log_scroll.pack(side=tk.RIGHT, fill=tk.Y)

        # Configure color tags for console
        self.log_txt.tag_config("INFO", foreground="#38BDF8")
        self.log_txt.tag_config("SUCCESS", foreground="#4ADE80")
        self.log_txt.tag_config("ERROR", foreground="#F87171")
        self.log_txt.tag_config("WARNING", foreground="#FBBF24")
        self.log_txt.tag_config("DEBUG", foreground="#94A3B8")

    def _start_campaign_run(self):
        camp_val = self.runner_campaign_var.get()
        if not camp_val:
            messagebox.showwarning("Warning", "Please select a campaign to execute.")
            return

        camp_id = int(camp_val.split(" - ")[0])
        campaign = self.db.get_campaign(camp_id)
        if not campaign:
            messagebox.showerror("Error", "Campaign not found.")
            return

        account = self.db.get_account(campaign["account_id"])
        if not account or not account.get("access_token"):
            messagebox.showerror("Error", "Associated Facebook account access token is missing.")
            return

        targets = campaign.get("targets", [])
        if not targets:
            messagebox.showwarning("Warning", "This campaign has no target groups assigned.")
            return

        self.btn_run.config(state=tk.DISABLED)
        self.btn_pause.config(state=tk.NORMAL, text="⏸ Pause")
        self.btn_stop.config(state=tk.NORMAL)
        self.btn_open_csv.config(state=tk.DISABLED)
        self.progress_bar["value"] = 0
        self.progress_bar["maximum"] = len(targets)
        self.log_txt.delete("1.0", tk.END)

        self.runner.start_campaign(
            campaign_data=campaign,
            access_token=account["access_token"],
            on_log=self._handle_runner_log,
            on_progress=self._handle_runner_progress,
            on_finished=self._handle_runner_finished,
            auto_export_csv=True
        )

    def _toggle_pause(self):
        if self.btn_pause["text"] == "⏸ Pause":
            self.runner.pause()
            self.btn_pause.config(text="▶ Resume")
            self.progress_lbl.config(text="Status: PAUSED")
        else:
            self.runner.resume()
            self.btn_pause.config(text="⏸ Pause")
            self.progress_lbl.config(text="Status: RUNNING")

    def _stop_campaign_run(self):
        if messagebox.askyesno("Stop Campaign", "Are you sure you want to stop the active campaign?"):
            self.runner.stop()
            self.progress_lbl.config(text="Status: Stopping...")

    def _handle_runner_log(self, message: str, level: str):
        def _update():
            self.log_txt.insert(tk.END, message + "\n", level)
            self.log_txt.see(tk.END)
        self.root.after(0, _update)

    def _handle_runner_progress(self, current: int, total: int, status_text: str):
        def _update():
            self.progress_bar["value"] = current
            self.progress_lbl.config(text=f"[{current}/{total}] {status_text}")
        self.root.after(0, _update)

    def _handle_runner_finished(self, summary: Dict[str, Any]):
        def _update():
            self.btn_run.config(state=tk.NORMAL)
            self.btn_pause.config(state=tk.DISABLED, text="⏸ Pause")
            self.btn_stop.config(state=tk.DISABLED)
            status = summary.get("status", "COMPLETED")
            csv_p = summary.get("csv_path")
            self.last_exported_csv = csv_p

            if csv_p:
                self.btn_open_csv.config(state=tk.NORMAL)

            self.progress_lbl.config(text=f"Status: {status} ({summary.get('success', 0)} Success, {summary.get('failed', 0)} Failed)")
            self._refresh_analytics_logs()
            messagebox.showinfo("Campaign Done", f"Execution finished!\n\nSuccess: {summary.get('success')}\nFailed: {summary.get('failed')}\nTotal: {summary.get('total')}")
        self.root.after(0, _update)

    def _open_latest_csv(self):
        if self.last_exported_csv and os.path.exists(self.last_exported_csv):
            try:
                if os.name == "nt":
                    os.startfile(self.last_exported_csv)
                else:
                    subprocess.call(["xdg-open", self.last_exported_csv])
            except Exception as e:
                messagebox.showerror("Error", f"Could not open file: {e}")

    # =========================================================================
    # TAB 5: ANALYTICS & REPORTS
    # =========================================================================

    def _build_analytics_tab(self):
        # Top Toolbar
        bar = ttk.Frame(self.tab_analytics)
        bar.pack(fill=tk.X, pady=(0, 10))

        ttk.Button(bar, text="🔄 Refresh Logs", command=self._refresh_analytics_logs).pack(side=tk.LEFT, padx=(0, 10))
        ttk.Button(bar, text="📥 Export to CSV...", command=self._export_analytics_csv, style="Accent.TButton").pack(side=tk.LEFT)

        # Logs Table
        table_frame = ttk.Frame(self.tab_analytics)
        table_frame.pack(fill=tk.BOTH, expand=True)

        cols = ("id", "campaign", "group_name", "status", "http_code", "post_id", "error", "timestamp")
        self.logs_tree = ttk.Treeview(table_frame, columns=cols, show="headings", selectmode="browse")
        self.logs_tree.heading("id", text="ID")
        self.logs_tree.heading("campaign", text="Campaign")
        self.logs_tree.heading("group_name", text="Target Group")
        self.logs_tree.heading("status", text="Status")
        self.logs_tree.heading("http_code", text="HTTP")
        self.logs_tree.heading("post_id", text="FB Post ID")
        self.logs_tree.heading("error", text="Error Details / Message")
        self.logs_tree.heading("timestamp", text="Timestamp")

        self.logs_tree.column("id", width=40, anchor=tk.CENTER)
        self.logs_tree.column("campaign", width=140)
        self.logs_tree.column("group_name", width=180)
        self.logs_tree.column("status", width=90, anchor=tk.CENTER)
        self.logs_tree.column("http_code", width=60, anchor=tk.CENTER)
        self.logs_tree.column("post_id", width=140)
        self.logs_tree.column("error", width=260)
        self.logs_tree.column("timestamp", width=140)

        scrollbar = ttk.Scrollbar(table_frame, orient=tk.VERTICAL, command=self.logs_tree.yview)
        self.logs_tree.configure(yscroll=scrollbar.set)
        self.logs_tree.pack(side=tk.LEFT, fill=tk.BOTH, expand=True)
        scrollbar.pack(side=tk.RIGHT, fill=tk.Y)

    def _refresh_analytics_logs(self):
        logs = self.db.get_logs(limit=500)
        for item in self.logs_tree.get_children():
            self.logs_tree.delete(item)

        for log in logs:
            self.logs_tree.insert(
                "",
                tk.END,
                values=(
                    log["id"],
                    log.get("campaign_name") or "N/A",
                    log["group_name"],
                    log["status"],
                    log.get("response_code") or "-",
                    log.get("fb_post_id") or "-",
                    log.get("error_message") or "Success",
                    log["timestamp"]
                )
            )

    def _export_analytics_csv(self):
        path = filedialog.asksaveasfilename(
            defaultextension=".csv",
            filetypes=[("CSV Files", "*.csv")],
            initialfile="campaign_analytics_export.csv"
        )
        if path:
            success, msg, count = self.db.export_logs_to_csv(path)
            if success:
                messagebox.showinfo("Export Successful", f"Exported {count} log record(s) to:\n{path}")
            else:
                messagebox.showerror("Export Failed", msg)

    # =========================================================================
    # INITIALIZATION HELPERS
    # =========================================================================

    def _load_initial_data(self):
        self._refresh_accounts()
        self._load_campaigns_dropdown()
        self._refresh_analytics_logs()

    def _load_campaigns_dropdown(self):
        camps = self.db.get_campaigns()
        camp_values = [f"{c['id']} - {c['name']}" for c in camps]
        self.runner_campaign_combo["values"] = camp_values
        if camp_values and not self.runner_campaign_var.get():
            self.runner_campaign_combo.current(0)


def launch_gui():
    """Starts the Tkinter UI event loop."""
    root = tk.Tk()
    app = CampaignManagerGUI(root)
    root.mainloop()


if __name__ == "__main__":
    launch_gui()

"""
Facebook Group Campaign Manager - Main Application Launcher
Usage:
    python main.py          -> Launches modern Graphical User Interface (GUI)
    python main.py --cli    -> Runs in Command Line Interface mode
"""

import sys

def main():
    if "--cli" in sys.argv or "-c" in sys.argv:
        from cli import main as cli_main
        # Remove --cli / -c before passing to cli parser
        sys.argv = [arg for arg in sys.argv if arg not in ("--cli", "-c")]
        cli_main()
    else:
        try:
            from gui import launch_gui
            launch_gui()
        except ImportError as e:
            print(f"Error launching GUI: {e}")
            print("Falling back to CLI mode...")
            from cli import main as cli_main
            cli_main()

if __name__ == "__main__":
    main()

# Facebook Group Campaign Manager (Official Graph API)

A modular, production-ready Python desktop application designed to manage, schedule, personalize, and publish content to Facebook Groups using the **Official Meta / Facebook Graph API (v19.0+)**.

---

## 🌟 Key Features

1. **Multi-Account & Token Management:** Store and validate multiple Facebook Graph API access tokens securely in a local SQLite database.
2. **Automatic Group Synchronization:** Query `/me/groups` with automated pagination to fetch all managed/authorized Facebook Groups (IDs, names, member counts, admin status).
3. **Dynamic Template Personalization:**
   - **Dynamic Tokens:** `[GROUP_NAME]`, `[GROUP_ID]`, `[DATE]`, `[TIME]`, `[DATETIME]`, `[RANDOM_NUMBER]`, `[RANDOM_ID]`
   - **Nested Spintax Engine:** `{Hello|Hi|Greetings}, check out this {exciting|new|exclusive} deal!`
4. **Rich Media Support:** Construct payloads for **Text/Links** (`/feed`), **Photos** (`/photos`), and **Videos** (`/videos`).
5. **Intelligent Rate Limiting & Scheduling:** Configurable random time delays (`Min Delay` to `Max Delay`) between API requests to strictly respect Facebook server limits and monitor `X-App-Usage` headers.
6. **Campaign Persistence:** Save full campaign setups (message templates, media attachments, delay intervals, target groups) to re-run anytime.
7. **Execution Controls:** Background threading with real-time UI logging, progress bars, Pause, Resume, and Stop controls.
8. **Automated CSV Analytics & Reporting:** Real-time logging of HTTP status codes, Facebook Post IDs, and error diagnostics with auto-generated and on-demand CSV exports.
9. **Dual Interfaces:** Modern Tkinter/ttk Graphical User Interface (GUI) + Command Line Interface (CLI).

---

## 📁 Project Architecture

```
facebook_campaign_manager/
│
├── main.py               # Unified application launcher (GUI / CLI)
├── gui.py                # Modern Tkinter/ttk desktop application
├── cli.py                # Terminal command-line tool for headless automation
├── database.py           # SQLite manager (Schema, CRUD, CSV export)
├── graph_api.py          # Official Meta Graph API client (v19.0+)
├── template_engine.py    # Spintax parser & dynamic variable replacer
├── campaign_runner.py    # Background threaded execution & delay scheduler
├── requirements.txt      # Python dependencies
├── README.md             # Project documentation
└── SETUP_GUIDE.md        # Step-by-step Facebook App & Token guide
```

---

## 🗄️ Database Schema

The local SQLite database (`campaign_manager.db`) stores:
- `accounts`: ID, Name, FB User ID, Access Token, Token Type, Timestamp.
- `groups`: ID, Account ID, Group ID, Group Name, Privacy, Member Count, Admin Status, Updated At.
- `campaigns`: ID, Name, Account ID, Template Text, Media Type, Media Path, Link URL, Min/Max Delays.
- `campaign_targets`: ID, Campaign ID, Group ID, Group Name (Many-to-Many target mapping).
- `post_logs`: ID, Campaign ID, Campaign Name, Group ID, Group Name, Status (`SUCCESS`/`FAILED`), HTTP Response Code, FB Post ID, Error Reason, Timestamp.

---

## 🚀 Quick Start

### 1. Installation

Ensure you have Python 3.8+ installed:

```bash
cd facebook_campaign_manager
pip install -r requirements.txt
```

### 2. Launching the GUI

```bash
python main.py
```

### 3. Launching the CLI

```bash
# View all CLI commands
python main.py --cli --help

# Test spintax & dynamic tokens
python main.py --cli test-template --template "{Hey|Hello} [GROUP_NAME]! Ref #[RANDOM_NUMBER] posted at [TIME]."

# List saved campaigns
python main.py --cli campaigns list

# Execute a campaign by ID
python main.py --cli run --campaign-id 1

# Export execution logs to CSV
python main.py --cli export --output campaign_summary.csv
```

---

## ⚙️ Meta Developer App & Token Setup

Refer to [`SETUP_GUIDE.md`](./SETUP_GUIDE.md) for full instructions on how to:
1. Create a Facebook Developer App at `developers.facebook.com`.
2. Generate User & Page Access Tokens with required group permissions (`publish_to_groups`, `groups_access_member_info`).
3. Exchange short-lived tokens for 60-day Long-Lived Access Tokens.

# Facebook Group Campaign Manager Dependencies
# Core HTTP & API requests
requests>=2.31.0

# Standard Python 3.8+ built-in libraries used:
# sqlite3, csv, json, threading, tkinter, datetime, random, re, pathlib

# Facebook Graph API Setup & Token Guide

This guide walks you through setting up a Meta Developer App, requesting appropriate API permissions, generating Graph API Access Tokens, and converting short-lived tokens into 60-day Long-Lived Access Tokens.

---

## 1. Create a Facebook Developer Account & App

1. Go to the [Meta for Developers Portal](https://developers.facebook.com/) and log in with your Facebook account.
2. Click on **My Apps** in the top right corner.
3. Click the green **Create App** button.
4. Select **Other** or **Business** as the use case, then click **Next**.
5. Select **Business** or **None** as the app type, give your app a descriptive name (e.g., `Group Campaign Publisher`), enter your contact email, and click **Create App**.

---

## 2. Required Permissions

Depending on whether you are posting as a User or as a Page to groups, you will need the following permissions:

| Permission | Purpose |
| :--- | :--- |
| `groups_access_member_info` | Access group member lists and metadata |
| `publish_to_groups` | Publish posts and media to Facebook Groups (requires app installation in the target group) |
| `pages_manage_posts` | Publish posts on behalf of managed Facebook Pages |
| `pages_read_engagement` | Read engagement statistics and comments |
| `public_profile` | Retrieve basic user ID and name verification |

> **Note on App Review:** While your app is in **Development Mode**, you can post to any group where you are an admin. For production use with external groups or users, Meta requires submitting your app for App Review with a screencast demonstration.

---

## 3. Generating an Access Token via Graph API Explorer

1. In the Meta Developers dashboard, navigate to **Tools** > [**Graph API Explorer**](https://developers.facebook.com/tools/explorer/).
2. In the right panel:
   - **Meta App:** Select your newly created App.
   - **User or Page:** Select `User Token` (or `Page Access Token`).
   - Under **Permissions**, click **Add a Permission** and select:
     - `groups_access_member_info`
     - `publish_to_groups` (if available in your app type)
     - `pages_manage_posts`
3. Click **Generate Access Token**.
4. Log into your account and accept the permission dialogs.
5. Copy the generated token string.

---

## 4. Converting to a 60-Day Long-Lived User Access Token

By default, tokens generated via Graph API Explorer expire after 1 to 2 hours. To generate a **60-day Long-Lived Token**:

### Step 1: Obtain your App ID & App Secret
1. Go to your App Dashboard -> **App settings** -> **Basic**.
2. Copy your **App ID** and click **Show** to copy your **App Secret**.

### Step 2: Make the Exchange Request
Make a GET request to the Graph API token exchange endpoint using Python or your browser:

```http
GET https://graph.facebook.com/v19.0/oauth/access_token?  
    grant_type=fb_exchange_token&
    client_id={YOUR_APP_ID}&
    client_secret={YOUR_APP_SECRET}&
    fb_exchange_token={YOUR_SHORT_LIVED_TOKEN}
```

### Python Script to Generate Long-Lived Token:

```python
import requests

APP_ID = "YOUR_APP_ID"
APP_SECRET = "YOUR_APP_SECRET"
SHORT_TOKEN = "YOUR_SHORT_LIVED_TOKEN"

url = "https://graph.facebook.com/v19.0/oauth/access_token"
params = {
    "grant_type": "fb_exchange_token",
    "client_id": APP_ID,
    "client_secret": APP_SECRET,
    "fb_exchange_token": SHORT_TOKEN
}

response = requests.get(url, params=params)
data = response.json()

if "access_token" in data:
    print("Your 60-day Long-Lived Access Token:")
    print(data["access_token"])
else:
    print("Error exchanging token:", data)
```

---

## 5. Adding Your App to Your Facebook Group

If posting to a group via API:
1. Open the Facebook Group on facebook.com where you are an Admin.
2. Go to **Group Settings** (left sidebar).
3. Scroll to the bottom to **Manage advanced settings** > **Apps**.
4. Click **Add Apps**, search for your Developer App name, and click **Add**.

---

## 6. Using the Token in the Campaign Manager

1. Launch the application: `python main.py`.
2. Go to **Tab 1: Accounts & API Tokens**.
3. Enter an account nickname and paste your Access Token.
4. Click **Verify Token** to confirm connectivity.
5. Click **Save Account**.
6. Switch to **Tab 2: Groups & Targets** and click **Fetch / Sync Groups via API**.

"""
Template Engine for Facebook Group Campaign Manager
Supports:
1. Spintax syntax parsing (e.g. "{Hello|Hi|Greetings}, check out this {update|news|offer}!")
   Supports nested spintax like "{Good {morning|afternoon}|Hello} everyone".
2. Dynamic replacement tokens:
   - [TIME]: Current time (HH:MM:SS)
   - [DATE]: Current date (YYYY-MM-DD)
   - [DATETIME]: Full current date and time
   - [GROUP_NAME]: Name of the target Facebook Group
   - [GROUP_ID]: Facebook Group ID
   - [RANDOM_NUMBER]: Random 4-digit number (e.g. 8421)
   - [RANDOM_ID]: Random alphanumeric reference code (e.g. #REF-9382)
"""

import re
import random
import string
from datetime import datetime
from typing import Dict, Any, Optional


class TemplateEngine:
    """Parses spintax and replaces dynamic tokens for post personalization."""

    SPINTAX_PATTERN = re.compile(r"\{([^{}]+)\}")

    @classmethod
    def parse_spintax(cls, text: str) -> str:
        """
        Recursively resolves spintax blocks like {Option A|Option B|Option C}.
        Handles nested spintax structures correctly.
        """
        if not text:
            return ""

        # Continue replacing inner curly braces until none remain
        while cls.SPINTAX_PATTERN.search(text):
            text = cls.SPINTAX_PATTERN.sub(
                lambda m: random.choice(m.group(1).split("|")),
                text
            )
        return text

    @classmethod
    def render(
        cls,
        template: str,
        context: Optional[Dict[str, Any]] = None,
        enable_spintax: bool = True
    ) -> str:
        """
        Renders a template by resolving spintax and replacing contextual variables.

        Args:
            template: The raw string template with placeholders.
            context: Dictionary containing dynamic context (e.g. group_name, group_id).
            enable_spintax: Whether to process spintax options.

        Returns:
            The fully rendered string ready for publishing.
        """
        if not template:
            return ""

        ctx = context or {}
        now = datetime.now()

        # Step 1: Spintax processing
        rendered = cls.parse_spintax(template) if enable_spintax else template

        # Step 2: Extract or generate dynamic values
        group_name = str(ctx.get("group_name", "Valued Group"))
        group_id = str(ctx.get("group_id", "000000000"))
        rand_num = str(random.randint(1000, 9999))
        rand_ref = "REF-" + "".join(random.choices(string.ascii_uppercase + string.digits, k=6))

        token_map = {
            r"\[TIME\]": now.strftime("%H:%M:%S"),
            r"\[DATE\]": now.strftime("%Y-%m-%d"),
            r"\[DATETIME\]": now.strftime("%Y-%m-%d %H:%M:%S"),
            r"\[GROUP_NAME\]": group_name,
            r"\[GROUP_ID\]": group_id,
            r"\[RANDOM_NUMBER\]": rand_num,
            r"\[RANDOM_ID\]": rand_ref,
        }

        # Step 3: Replace tokens case-insensitively
        for pattern, value in token_map.items():
            rendered = re.sub(pattern, value, rendered, flags=re.IGNORECASE)

        return rendered

    @classmethod
    def get_supported_tags(cls) -> Dict[str, str]:
        """Returns a helper dictionary of supported tags and their descriptions."""
        return {
            "[GROUP_NAME]": "Target Facebook Group Name",
            "[GROUP_ID]": "Target Facebook Group ID",
            "[DATE]": "Current Date (YYYY-MM-DD)",
            "[TIME]": "Current Time (HH:MM:SS)",
            "[DATETIME]": "Current Date and Time",
            "[RANDOM_NUMBER]": "Random 4-Digit Number",
            "[RANDOM_ID]": "Random Ref Code (e.g. REF-X82A)",
            "{Option1|Option2}": "Spintax Random Variation"
        }

"""
Unit Tests for Facebook Group Campaign Manager Modules
"""

import os
import unittest
import tempfile
from database import DatabaseManager
from template_engine import TemplateEngine
from graph_api import FacebookGraphAPI


class TestDatabaseManager(unittest.TestCase):

    def setUp(self):
        # Create a temporary SQLite database file for testing
        self.temp_db = tempfile.NamedTemporaryFile(delete=False, suffix=".db")
        self.temp_db.close()
        self.db = DatabaseManager(db_path=self.temp_db.name)

    def tearDown(self):
        if os.path.exists(self.temp_db.name):
            os.remove(self.temp_db.name)

    def test_account_crud(self):
        acc_id = self.db.add_account(name="Test Account", access_token="EAAX_MOCK_TOKEN", fb_user_id="10001")
        self.assertIsInstance(acc_id, int)

        acc = self.db.get_account(acc_id)
        self.assertIsNotNone(acc)
        self.assertEqual(acc["name"], "Test Account")
        self.assertEqual(acc["fb_user_id"], "10001")

        accounts = self.db.get_accounts()
        self.assertEqual(len(accounts), 1)

        self.db.delete_account(acc_id)
        self.assertIsNone(self.db.get_account(acc_id))

    def test_group_sync(self):
        acc_id = self.db.add_account(name="Test Group Acc", access_token="TOKEN_ABC")
        mock_groups = [
            {"id": "111", "name": "Marketing Masters", "privacy": "CLOSED", "member_count": 5000, "administrator": True},
            {"id": "222", "name": "Tech Innovators", "privacy": "OPEN", "member_count": 1200, "administrator": False}
        ]
        count = self.db.sync_groups_for_account(acc_id, mock_groups)
        self.assertEqual(count, 2)

        groups = self.db.get_groups_for_account(acc_id)
        self.assertEqual(len(groups), 2)
        group_names = [g["group_name"] for g in groups]
        self.assertIn("Marketing Masters", group_names)
        self.assertIn("Tech Innovators", group_names)

    def test_campaign_crud_and_targets(self):
        acc_id = self.db.add_account(name="Camp Acc", access_token="TOKEN")
        targets = [
            {"group_id": "111", "group_name": "Group 1"},
            {"group_id": "222", "group_name": "Group 2"}
        ]
        camp_id = self.db.save_campaign(
            name="Holiday Promo 2026",
            account_id=acc_id,
            template_text="Hello [GROUP_NAME]!",
            media_type="text",
            min_delay_sec=30,
            max_delay_sec=90,
            target_groups=targets
        )
        self.assertIsInstance(camp_id, int)

        camp = self.db.get_campaign(camp_id)
        self.assertIsNotNone(camp)
        self.assertEqual(camp["name"], "Holiday Promo 2026")
        self.assertEqual(len(camp["targets"]), 2)

    def test_logging_and_csv_export(self):
        log_id = self.db.log_post_result(
            campaign_id=1,
            campaign_name="Test Camp",
            group_id="999",
            group_name="Test Group",
            status="SUCCESS",
            response_code=200,
            fb_post_id="999_123456"
        )
        self.assertIsInstance(log_id, int)

        logs = self.db.get_logs(limit=10)
        self.assertEqual(len(logs), 1)
        self.assertEqual(logs[0]["status"], "SUCCESS")

        temp_csv = tempfile.NamedTemporaryFile(delete=False, suffix=".csv")
        temp_csv.close()
        try:
            success, path, count = self.db.export_logs_to_csv(temp_csv.name)
            self.assertTrue(success)
            self.assertEqual(count, 1)
            self.assertTrue(os.path.exists(path))
        finally:
            if os.path.exists(temp_csv.name):
                os.remove(temp_csv.name)


class TestTemplateEngine(unittest.TestCase):

    def test_spintax(self):
        text = "{Hello|Hi|Greetings} world"
        rendered = TemplateEngine.parse_spintax(text)
        self.assertTrue(rendered in ["Hello world", "Hi world", "Greetings world"])

    def test_nested_spintax(self):
        text = "{Good {morning|evening}|Hello} everyone"
        rendered = TemplateEngine.parse_spintax(text)
        self.assertTrue(rendered in ["Good morning everyone", "Good evening everyone", "Hello everyone"])

    def test_dynamic_variables(self):
        template = "Welcome to [GROUP_NAME]! Posted on [DATE] at [TIME] with ref #[RANDOM_NUMBER]."
        context = {"group_name": "Dev Community", "group_id": "456"}
        rendered = TemplateEngine.render(template, context=context)

        self.assertIn("Welcome to Dev Community!", rendered)
        self.assertNotIn("[GROUP_NAME]", rendered)
        self.assertNotIn("[DATE]", rendered)
        self.assertNotIn("[TIME]", rendered)
        self.assertNotIn("[RANDOM_NUMBER]", rendered)


class TestGraphAPIInterface(unittest.TestCase):

    def test_initialization(self):
        api = FacebookGraphAPI("EAAB_DUMMY_TOKEN")
        self.assertEqual(api.access_token, "EAAB_DUMMY_TOKEN")
        self.assertEqual(api._build_url("/me"), "https://graph.facebook.com/v19.0/me")


if __name__ == "__main__":
    unittest.main()

"""
Campaign Execution Engine for Facebook Group Campaign Manager
Runs campaigns in background worker threads with:
- Dynamic template rendering per group
- Rich media routing (Text, Photo, Video)
- Controlled random rate-limit delays between requests
- Pause, Resume, and Cancel mechanisms
- Real-time event callbacks for GUI & CLI logging
- Automatic post-campaign CSV report generation
"""

import time
import random
import threading
from datetime import datetime
from typing import Dict, Any, List, Optional, Callable

from database import DatabaseManager
from graph_api import FacebookGraphAPI
from template_engine import TemplateEngine


class CampaignRunner:
    """Orchestrates campaign posting routines asynchronously."""

    def __init__(self, db: DatabaseManager):
        self.db = db
        self._thread: Optional[threading.Thread] = None
        self._stop_event = threading.Event()
        self._pause_event = threading.Event()
        self._is_running = False

    @property
    def is_running(self) -> bool:
        return self._is_running

    def start_campaign(
        self,
        campaign_data: Dict[str, Any],
        access_token: str,
        on_log: Optional[Callable[[str, str], None]] = None,
        on_progress: Optional[Callable[[int, int, str], None]] = None,
        on_finished: Optional[Callable[[Dict[str, Any]], None]] = None,
        auto_export_csv: bool = True
    ) -> bool:
        """
        Launches campaign execution in a dedicated background worker thread.
        """
        if self._is_running:
            return False

        self._stop_event.clear()
        self._pause_event.clear()
        self._is_running = True

        self._thread = threading.Thread(
            target=self._run_loop,
            args=(campaign_data, access_token, on_log, on_progress, on_finished, auto_export_csv),
            daemon=True
        )
        self._thread.start()
        return True

    def pause(self) -> None:
        """Pauses the execution loop."""
        self._pause_event.set()

    def resume(self) -> None:
        """Resumes the execution loop."""
        self._pause_event.clear()

    def stop(self) -> None:
        """Signals the campaign loop to terminate gracefully."""
        self._stop_event.set()
        self._pause_event.clear()

    def _sleep_with_cancel_check(self, seconds: float, on_log: Optional[Callable[[str, str], None]]) -> bool:
        """
        Sleeps for the specified seconds in small 0.5s increments,
        checking for stop or pause signals. Returns False if cancelled.
        """
        start_time = time.time()
        while time.time() - start_time < seconds:
            if self._stop_event.is_set():
                return False

            while self._pause_event.is_set():
                if self._stop_event.is_set():
                    return False
                time.sleep(0.5)

            time.sleep(0.5)
        return True

    def _run_loop(
        self,
        campaign: Dict[str, Any],
        access_token: str,
        on_log: Optional[Callable[[str, str], None]],
        on_progress: Optional[Callable[[int, int, str], None]],
        on_finished: Optional[Callable[[Dict[str, Any]], None]],
        auto_export_csv: bool
    ) -> None:
        """Main posting routine executing in background."""
        api = FacebookGraphAPI(access_token)
        campaign_id = campaign.get("id")
        campaign_name = campaign.get("name", "Active Campaign")
        template = campaign.get("template_text", "")
        media_type = campaign.get("media_type", "text")
        media_path = campaign.get("media_path")
        link_url = campaign.get("link_url")
        min_delay = max(1, int(campaign.get("min_delay_sec", 60)))
        max_delay = max(min_delay, int(campaign.get("max_delay_sec", 180)))
        targets: List[Dict[str, Any]] = campaign.get("targets", [])

        total_targets = len(targets)
        success_count = 0
        failure_count = 0

        def log(msg: str, level: str = "INFO"):
            if on_log:
                on_log(f"[{datetime.now().strftime('%H:%M:%S')}] [{level}] {msg}", level)

        log(f"Starting Campaign '{campaign_name}' with {total_targets} target group(s).", "INFO")

        if total_targets == 0:
            log("No target groups selected. Campaign aborted.", "WARNING")
            self._is_running = False
            if on_finished:
                on_finished({"status": "ABORTED", "success": 0, "failed": 0, "total": 0})
            return

        for index, target in enumerate(targets, start=1):
            if self._stop_event.is_set():
                log("Campaign stopped by user.", "WARNING")
                break

            # Handle pause state
            while self._pause_event.is_set():
                if self._stop_event.is_set():
                    break
                time.sleep(0.5)

            group_id = str(target.get("group_id"))
            group_name = target.get("group_name", f"Group {group_id}")

            if on_progress:
                on_progress(index, total_targets, f"Posting to {group_name} ({index}/{total_targets})...")

            # Render dynamic personalized template
            context = {
                "group_name": group_name,
                "group_id": group_id
            }
            rendered_message = TemplateEngine.render(template, context=context, enable_spintax=True)
            log(f"[{index}/{total_targets}] Dispatching to '{group_name}' (ID: {group_id})...", "INFO")

            # Execute API call based on media type
            success = False
            code = 0
            post_id = None
            err_msg = ""

            try:
                if media_type == "image" and media_path:
                    success, code, post_id, err_msg = api.publish_photo_post(
                        group_id=group_id,
                        caption=rendered_message,
                        image_path=media_path
                    )
                elif media_type == "video" and media_path:
                    success, code, post_id, err_msg = api.publish_video_post(
                        group_id=group_id,
                        description=rendered_message,
                        video_path=media_path
                    )
                else: # Default text / feed post
                    success, code, post_id, err_msg = api.publish_text_post(
                        group_id=group_id,
                        message=rendered_message,
                        link=link_url
                    )
            except Exception as ex:
                success = False
                code = 500
                err_msg = f"Unexpected execution exception: {str(ex)}"

            # Record post log in database
            status_str = "SUCCESS" if success else "FAILED"
            self.db.log_post_result(
                campaign_id=campaign_id,
                campaign_name=campaign_name,
                group_id=group_id,
                group_name=group_name,
                status=status_str,
                response_code=code,
                fb_post_id=post_id,
                error_message=None if success else err_msg
            )

            if success:
                success_count += 1
                log(f"-> SUCCESS in '{group_name}'! FB Post ID: {post_id}", "SUCCESS")
            else:
                failure_count += 1
                log(f"-> FAILED in '{group_name}' (HTTP {code}): {err_msg}", "ERROR")

            # Random rate-limit delay before next post (unless last group)
            if index < total_targets and not self._stop_event.is_set():
                delay = random.randint(min_delay, max_delay)
                log(f"Waiting {delay}s rate-limit interval before next request...", "DEBUG")
                if not self._sleep_with_cancel_check(delay, on_log):
                    log("Wait interval interrupted. Terminating.", "WARNING")
                    break

        self._is_running = False
        summary = {
            "status": "COMPLETED" if not self._stop_event.is_set() else "STOPPED",
            "campaign_id": campaign_id,
            "campaign_name": campaign_name,
            "success": success_count,
            "failed": failure_count,
            "total": total_targets,
            "csv_path": None
        }

        # Auto-export summary report CSV if enabled
        if auto_export_csv and (success_count > 0 or failure_count > 0):
            timestamp_str = datetime.now().strftime("%Y%m%d_%H%M%S")
            csv_filename = f"reports/campaign_{campaign_name.replace(' ', '_')}_{timestamp_str}.csv"
            exp_success, path_or_err, rows = self.db.export_logs_to_csv(csv_filename, campaign_id=campaign_id)
            if exp_success:
                summary["csv_path"] = path_or_err
                log(f"Campaign analytics CSV report generated: {path_or_err} ({rows} records)", "SUCCESS")
            else:
                log(f"Failed to generate CSV report: {path_or_err}", "WARNING")

        log(f"Campaign Finished: {success_count} Success, {failure_count} Failed out of {total_targets} total.", "INFO")

        if on_finished:
            on_finished(summary)
