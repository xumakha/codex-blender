"""Short project labels, separate from the video's complete title and script."""
import re
import unicodedata


def topic_name(title, proposed=None):
    """Use the planner's topic, with a conservative fallback for saved headlines."""
    candidate = unicodedata.normalize('NFC', proposed or '').strip()
    if not candidate:
        candidate = unicodedata.normalize('NFC', title or '').strip()
        # Older projects used the complete introductory headline as their name.
        # Strip this framing without maintaining a list of possible video topics.
        candidate = re.sub(r'^chúc\s+mừng\s*[,!:—–-]?\s*', '', candidate, flags=re.I)
        candidate = re.sub(r'^(?:bạn\s+)?(?:đã\s+)?phát\s+minh\s+ra\s+', '', candidate, flags=re.I)
    candidate = re.sub(r'\s+', ' ', candidate).strip(' \t\r\n.,!?;:—–-\"\'“”‘’')
    if len(candidate) > 80:
        candidate = candidate[:80].rsplit(' ', 1)[0].rstrip('.,!?;:—–-')
    return candidate.upper() or 'VIDEO MỚI'
