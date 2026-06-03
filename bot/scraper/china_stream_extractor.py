import aiohttp
import re
import urllib.parse
from bs4 import BeautifulSoup

HEADERS = {
    'User-Agent': 'Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/115.0.0.0 Safari/537.36'
}

def unpack_packer(packed_js: str) -> str:
    """
    Decodes Dean Edwards P.A.C.K.E.R. obfuscated JavaScript.
    """
    try:
        split_idx = packed_js.rfind(".split('|')")
        if split_idx == -1:
            return ""
            
        return_idx = packed_js.find("return p}")
        if return_idx == -1:
            return ""
            
        args_str = packed_js[return_idx + 9:].strip()
        if args_str.startswith("("):
            args_str = args_str[1:]
        if args_str.endswith(")"):
            args_str = args_str[:-1]
        if args_str.endswith(")"):
            args_str = args_str[:-1]
            
        first_quote = args_str.find("'")
        if first_quote == -1:
            first_quote = args_str.find('"')
            
        comma_match = re.search(r"',\s*(\d+)\s*,\s*(\d+)\s*,\s*'", args_str)
        if not comma_match:
            comma_match = re.search(r'",\s*(\d+)\s*,\s*(\d+)\s*,\s*"', args_str)
        if not comma_match:
            return ""
            
        payload_end_idx = comma_match.start()
        payload = args_str[first_quote + 1:payload_end_idx]
        
        a = int(comma_match.group(1))
        c = int(comma_match.group(2))
        
        k_start = comma_match.end()
        k_end = args_str.find("'.split('|')")
        if k_end == -1:
            k_end = args_str.find('".split(\'|\')')
        if k_end == -1:
            k_end = args_str.find('".split("|")')
        if k_end == -1:
            return ""
            
        k = args_str[k_start:k_end].split('|')
        
        def baseN_to_int(s, b):
            chars = "0123456789abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ"
            val = 0
            for char in s:
                val = val * b + chars.index(char)
            return val

        def replace_word(match_obj):
            word = match_obj.group(0)
            try:
                val = baseN_to_int(word, a)
                if val < len(k) and k[val]:
                    return k[val]
                return word
            except Exception:
                return word

        payload = payload.replace(r"\'", "'").replace(r'\"', '"')
        unpacked = re.sub(r"\b[0-9a-zA-Z]+\b", replace_word, payload)
        return unpacked
    except Exception as e:
        print(f"Error in packer unpack: {e}")
        return ""

async def extract_direct_m3u8(iframe_url: str) -> str:
    """
    Given an iframe player embed URL, fetches the player content,
    extracts the stream sources, unpacks them if obfuscated, and returns the direct .m3u8 link.
    """
    parsed_iframe = urllib.parse.urlparse(iframe_url)
    origin = f"{parsed_iframe.scheme}://{parsed_iframe.netloc}"
    
    headers = HEADERS.copy()
    headers['Referer'] = 'http://45.11.57.199/'
    
    html = ""
    for attempt in range(2):
        try:
            async with aiohttp.ClientSession(headers=headers) as session:
                async with session.get(iframe_url, timeout=10 + (attempt * 5)) as resp:
                    if resp.status == 200:
                        html = await resp.text()
                        if html:
                            break
        except Exception as e:
            print(f"[Attempt {attempt+1}/2] Error fetching iframe content: {e}")
            if attempt < 1:
                import asyncio
                await asyncio.sleep(1)

    if not html:
        return ""
            
    # Case 1: Direct un-obfuscated .m3u8 in HTML (e.g. Turbovid)
    m3u8_matches = re.findall(r'https?://[^\s"\'\`]+?\.m3u8[^\s"\'\`]*', html)
    if m3u8_matches:
        for link in m3u8_matches:
            if "histats" not in link and "yandex" not in link:
                return link
                
    # Case 2: P.A.C.K.E.R. obfuscated code (e.g. FileLions / Streamwish)
    soup = BeautifulSoup(html, 'html.parser')
    scripts = soup.find_all('script')
    
    for script in scripts:
        script_text = script.string
        if script_text and "eval(function(p,a,c,k,e,d)" in script_text:
            unpacked = unpack_packer(script_text)
            if unpacked:
                unpacked_m3u8s = re.findall(r'[^\s"\'\`]+?\.m3u8[^\s"\'\`]*', unpacked)
                for link in unpacked_m3u8s:
                    if "histats" not in link and "yandex" not in link:
                        if link.startswith("/") or not link.startswith("http"):
                            link = urllib.parse.urljoin(origin, link)
                        return link
                        
    return ""
