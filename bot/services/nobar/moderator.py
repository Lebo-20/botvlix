import os
import re
import datetime

class ChatModerator:
    def __init__(self, config_path: str = "bot/web_player/banned_words.txt", log_path: str = "bot/web_player/moderation.log"):
        self.config_path = config_path
        self.log_path = log_path
        self.banned_words = set()
        self.load_banned_words()

    def load_banned_words(self):
        # Default swear words in Indonesian and English
        default_words = [
            # Indonesian Swear Words
            "anjing", "babi", "monyet", "bangsat", "kontol", "memek", "ngentot", "peler", "jembut", 
            "goblok", "tolol", "bgst", "kntl", "pantek", "itil", "bajingan", "asu", "lonte", "pecun",
            # English Swear Words
            "fuck", "shit", "bitch", "asshole", "cunt", "dick", "pussy", "bastard", "crap", "whore",
            "faggot", "nigger", "motherfuck", "cock"
        ]
        
        # Ensure directories exist
        os.makedirs(os.path.dirname(self.config_path), exist_ok=True)
        
        if not os.path.exists(self.config_path):
            try:
                with open(self.config_path, "w", encoding="utf-8") as f:
                    f.write("# Banned Words Config File\n")
                    f.write("# Add one word per line. Lines starting with # are ignored.\n\n")
                    for word in default_words:
                        f.write(f"{word}\n")
            except Exception as e:
                print(f"Error creating banned words config: {e}")
                
        # Load from file
        try:
            with open(self.config_path, "r", encoding="utf-8") as f:
                for line in f:
                    line = line.strip()
                    if line and not line.startswith("#"):
                        self.banned_words.add(line.lower())
        except Exception as e:
            print(f"Error reading banned words: {e}")
            self.banned_words = set(default_words)

    def log_moderation(self, user_id: int, username: str, room_code: str, raw_msg: str, censored_msg: str, reason: str):
        os.makedirs(os.path.dirname(self.log_path), exist_ok=True)
        timestamp = datetime.datetime.now().strftime("%Y-%m-%d %H:%M:%S")
        log_entry = f"[{timestamp}] [Room: {room_code}] [User: {username} ({user_id})] [Reason: {reason}]\n  Raw: {raw_msg}\n  Censored: {censored_msg}\n"
        try:
            with open(self.log_path, "a", encoding="utf-8") as f:
                f.write(log_entry)
        except Exception as e:
            print(f"Error writing moderation log: {e}")

    def censor_text(self, text: str, user_id: int, username: str, room_code: str) -> tuple[str, bool]:
        censored = False
        reasons = []
        result = text

        # 1. Detect and censor Links / URLs (replace with [LINK DISEMBUNYIKAN])
        # Regex matches HTTP/HTTPS links and www. domains
        link_pattern = re.compile(r'\b(?:https?://|www\.)\S+\b', re.IGNORECASE)
        if link_pattern.search(result):
            result = link_pattern.sub("[LINK DISEMBUNYIKAN]", result)
            censored = True
            reasons.append("Dangerous links")

        # 2. Detect and censor Emails (replace with [DISENSOR])
        email_pattern = re.compile(r'\b[a-zA-Z0-9._%+-]+@[a-zA-Z0-9.-]+\.[a-zA-Z]{2,}\b')
        if email_pattern.search(result):
            result = email_pattern.sub("[DISENSOR]", result)
            censored = True
            reasons.append("Personal Info (Email)")

        # 3. Detect and censor Credit Cards (replace with [DISENSOR])
        # Simple pattern matching 13-16 digit numbers spaced or dashed
        cc_pattern = re.compile(r'\b(?:\d[ -]*?){13,16}\b')
        if cc_pattern.search(result):
            result = cc_pattern.sub("[DISENSOR]", result)
            censored = True
            reasons.append("Personal Info (Credit Card)")

        # 4. Detect and censor Phone Numbers (replace with [DISENSOR])
        # Matches indonesian numbers starting with 08 or +62, and general numbers >= 9 digits
        phone_pattern = re.compile(r'\b(?:\+?62|08|021)[0-9 -]{7,12}\b|\b\+?[0-9]{9,15}\b')
        if phone_pattern.search(result):
            result = phone_pattern.sub("[DISENSOR]", result)
            censored = True
            reasons.append("Personal Info (Phone Number)")

        # 5. Detect and censor Banned Swear Words (replace word characters with *)
        # We perform case-insensitive word matching
        for word in self.banned_words:
            # Word boundary pattern to avoid partial match issues (e.g. "ass" in "class")
            pattern = re.compile(rf'\b{re.escape(word)}\b', re.IGNORECASE)
            # Also handle simple letter repeat obfuscation (e.g. anjiiing)
            # Create a regex to match repeats of the characters
            char_pattern_str = r'\b' + "".join([rf"{c}+" for c in word]) + r'\b'
            repeat_pattern = re.compile(char_pattern_str, re.IGNORECASE)

            if pattern.search(result):
                result = pattern.sub("*" * len(word), result)
                censored = True
                if "Swear words" not in reasons:
                    reasons.append("Swear words")
            elif repeat_pattern.search(result):
                # Replace matching words with *
                matches = repeat_pattern.findall(result)
                for match in matches:
                    result = result.replace(match, "*" * len(match))
                censored = True
                if "Swear words" not in reasons:
                    reasons.append("Swear words")

        if censored:
            self.log_moderation(user_id, username, room_code, text, result, ", ".join(reasons))

        return result, censored

# Singleton instance
moderator = ChatModerator()
