import base64
import json
import os
from cryptography.fernet import Fernet

# Initialize Fernet cipher key (generated from BOT_TOKEN to stay consistent)
BOT_TOKEN = os.getenv("BOT_TOKEN", "default_secret_key_placeholder_12345")
# Fernet keys must be 32 bytes and base64 encoded.
# Let's derive it deterministically from the bot token.
import hashlib
key_32bytes = hashlib.sha256(BOT_TOKEN.encode('utf-8')).digest()
fernet_key = base64.urlsafe_b64encode(key_32bytes)
cipher = Fernet(fernet_key)

def decrypt_encrypted_content(enc_str: str) -> dict:
    """
    Veraflix encryptedContent decryption.
    It reverses the string and base64 decodes it.
    """
    if not enc_str:
        return {}
    
    rev = enc_str[::-1]
    
    # Try decoding with different base64 paddings
    for i in range(4):
        try:
            padded = rev + "=" * i
            decoded_bytes = base64.b64decode(padded)
            decoded_str = decoded_bytes.decode('utf-8')
            return json.loads(decoded_str)
        except Exception:
            pass
            
    return {}

def generate_watch_token(payload: dict) -> str:
    """
    Generates a secure watch token containing streaming state.
    """
    json_data = json.dumps(payload)
    token_bytes = cipher.encrypt(json_data.encode('utf-8'))
    long_token = token_bytes.decode('utf-8')
    
    # Generate a short ID prefixed with 'wt_'
    import secrets
    short_id = "wt_" + secrets.token_hex(6)
    
    try:
        from bot.database.db_helper import save_param_mapping
        save_param_mapping(short_id, long_token)
        return short_id
    except Exception as e:
        print(f"Error saving watch token mapping: {e}")
        return long_token

def decrypt_watch_token(token: str) -> dict:
    """
    Decrypts a watch token back to its dictionary payload.
    """
    if not token:
        return {}
        
    if token.startswith("wt_"):
        try:
            from bot.database.db_helper import get_param_mapping
            resolved = get_param_mapping(token)
            if resolved:
                token = resolved
        except Exception as e:
            print(f"Error resolving short watch token: {e}")
            
    try:
        decrypted_bytes = cipher.decrypt(token.encode('utf-8'))
        return json.loads(decrypted_bytes.decode('utf-8'))
    except Exception:
        return {}
