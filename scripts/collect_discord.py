"""Read-only test of the user's dedicated Discord announcement channel."""
import json
import os
import sys
import time
from pathlib import Path
from urllib.request import Request, urlopen
from urllib.error import HTTPError, URLError
from urllib.parse import urlsplit

CHANNELS = {'nte': '1583076109115986063', 'silver': '1583080938836074677'}
OUTPUT = Path('discord-test-output')


def request_json(path, token):
    for attempt in range(3):
        try:
            req = Request('https://discord.com/api/v10/' + path,
                          headers={'Authorization': 'Bot ' + token,
                                   'User-Agent': 'DiscordBot (https://github.com/klurang/Gametracker, 1.0)'})
            with urlopen(req, timeout=25) as response:
                return json.load(response)
        except HTTPError as exc:
            if exc.code == 429 and attempt < 2:
                try:
                    delay = float(json.loads(exc.read()).get('retry_after', 5))
                except (ValueError, TypeError):
                    delay = 5
                if delay > 60:
                    raise RuntimeError('Discord rate limit exceeds test budget') from None
                time.sleep(max(1, delay))
                continue
            if exc.code in (500, 502, 503, 504) and attempt < 2:
                time.sleep(5 * (attempt + 1))
                continue
            raise RuntimeError(f'Discord HTTP {exc.code}') from None
        except (URLError, TimeoutError):
            if attempt == 2:
                raise RuntimeError('Discord network request failed') from None
            time.sleep(5 * (attempt + 1))


def main():
    token = os.environ.get('DISCORD_BOT_TOKEN', '').strip()
    if not token:
        raise RuntimeError('DISCORD_BOT_TOKEN secret is missing')
    failed = []
    for game, channel_id in CHANNELS.items():
        print(f'DISCORD GAME: {game}', flush=True)
        try:
            collect_channel(game, channel_id, token)
        except Exception as exc:
            failed.append(game)
            print(f'DISCORD GAME FAILED: {game}: {str(exc) if isinstance(exc, RuntimeError) else type(exc).__name__}', file=sys.stderr)
    print(f'DISCORD CHANNEL SUMMARY: {len(CHANNELS)-len(failed)}/{len(CHANNELS)} successful')
    if failed:
        raise RuntimeError('Channel test failed: ' + ', '.join(failed))


def collect_channel(game, channel_id, token):
    output = OUTPUT / game
    channel = request_json(f'channels/{channel_id}', token)
    print('DISCORD CHANNEL OK:', channel.get('name'), channel.get('id'))
    messages = request_json(f'channels/{channel_id}/messages?limit=30', token)
    if not isinstance(messages, list):
        raise RuntimeError('Unexpected messages response')
    output.mkdir(parents=True, exist_ok=True)
    # Only forwarded webhook messages; do not export personal chat or credentials.
    forwarded = [m for m in messages if m.get('webhook_id') and m.get('type') != 12]
    print('DISCORD MESSAGES:', len(messages), 'FORWARDED:', len(forwarded))
    records = []
    count = 0
    for m in forwarded:
        attachments = []
        for a in m.get('attachments', []):
            url = a.get('url', '')
            ct = a.get('content_type', '') or ''
            suffix = Path(a.get('filename', '')).suffix.lower()
            if suffix not in ('.png', '.jpg', '.jpeg', '.webp', '.gif') or (ct and not ct.startswith('image/')):
                continue
            if urlsplit(url).scheme != 'https' or urlsplit(url).hostname not in ('cdn.discordapp.com', 'media.discordapp.net'):
                continue
            if a.get('size', 0) > 15 * 1024 * 1024 or count >= 30:
                continue
            name = f'{m["id"]}-{a["id"]}{suffix}'
            try:
                with urlopen(Request(url, headers={'User-Agent': 'Gametracker/1.0'}), timeout=25) as response:
                    data = response.read(15 * 1024 * 1024 + 1)
                if len(data) > 15 * 1024 * 1024:
                    raise ValueError('image too large')
                (output / name).write_bytes(data)
                attachments.append(name)
                count += 1
                print('DISCORD IMAGE OK:', name, len(data), 'bytes')
            except (HTTPError, URLError, TimeoutError, ValueError) as exc:
                print('DISCORD IMAGE FAILED:', type(exc).__name__)
        text = m.get('content', '') or ''
        embeds = [{'title': e.get('title', ''), 'description': e.get('description', '')} for e in m.get('embeds', [])]
        records.append({'id': m['id'], 'timestamp': m.get('timestamp'), 'content': text, 'embeds': embeds, 'images': attachments})
        print('DISCORD FORWARDED MESSAGE:', m['id'], m.get('timestamp'), 'text length=', len(text), 'images=', len(attachments))
    (output / 'messages.json').write_text(json.dumps(records, ensure_ascii=False, indent=2), encoding='utf-8')
    print('DISCORD SUMMARY:', len(records), 'forwarded messages;', count, 'downloaded images')
    if not records:
        print('No forwarded announcements yet. New published announcements are required for a full test.')


if __name__ == '__main__':
    try:
        main()
    except Exception as exc:
        print('DISCORD TEST FAILED:', str(exc) if isinstance(exc, RuntimeError) else type(exc).__name__, file=sys.stderr)
        sys.exit(1)
