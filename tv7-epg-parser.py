import json
import os.path
import argparse
from lxml import etree
import dateutil.parser
import requests
from stat import S_ISSOCK
from datetime import timedelta, datetime, timezone
import socket
import tempfile

import time

BASE_URL = "https://api.tv.init7.net/api/"
DATE_FORMAT = '%Y%m%d%H%M%S%z'
MAX_DOWNLOADS = 50
MAX_FILE_AGE = 48*60*60
MAX_PAGES = 10
MIN_COVERAGE = timedelta(hours=24)
MIN_REFRESH_AGE = 6*60*60
# Tvheadend keeps its own EPG database, so programmes that ended before this
# horizon are dropped instead of re-sent on every run.
KEEP_PAST = timedelta(hours=6)
TMP_FOLDER = "tmp/"
TVH_XMLTV_SOCKET = "epggrab/xmltv.sock"
# XMLTV requires programme children in DTD order, independent of JSON key
# order. The channel field emits <language> as well as setting the channel ID.
PROGRAMME_FIELDS = (
    'timeslot', 'title', 'sub_title', 'desc', 'credits', 'date', 'categories',
    'channel', 'icons', 'country', 'episode_num', 'episode_num_system',
    'premiere', 'subtitles', 'rating', 'star_rating',
)
CREDIT_ORDER = {
    role: index for index, role in enumerate((
        'director', 'actor', 'writer', 'adapter', 'producer', 'composer',
        'editor', 'presenter', 'commentator', 'guest',
    ))
}

arg_parser = argparse.ArgumentParser(
    description='fetch epg data from init7 and return it')
arg_parser.add_argument('--debug', '-d', action='store_true',
                        help='Enable Debugging')
args = vars(arg_parser.parse_args())

def addChannels(root_elem, channels_data):
    for result in channels_data:
        channel = etree.Element("channel")
        channel.set('id',  result['canonical_name'])
        name_elem = etree.SubElement(channel, "display-name")
        name_elem.text = result['name']
        ordernum_elem = etree.SubElement(channel, "display-name")
        ordernum_elem.text = str(result['ordernum'])  

        icon_elem = etree.SubElement(channel, "icon")
        icon_elem.set('src', result['logo'])
        root.append(channel)

def checkProgrammesUnique(iterator):
    try:
        first = next(iterator)
    except StopIteration:
        return False
    return not all(first['title'] == x['title'] for x in iterator)

def addProgrammes(root_elem, programme_data, cutoff):
    if(len(programme_data) == 0):
        return 0 # empty epg

    if(not checkProgrammesUnique(iter(programme_data))):
        if args['debug']:
            print("Skipping channel with placeholder data: "+ programme_data[0]['channel']['name'])
        return 0 # some channels only have placeholder data

    added = 0
    for result in programme_data:
        programme = etree.Element("programme")
        skip = False
        for key in PROGRAMME_FIELDS:
            if key not in result:
                continue
            value = result[key]
            if key == 'timeslot':
                startTime = dateutil.parser.isoparse(value['lower'])
                stopTime = dateutil.parser.isoparse(value['upper'])

                # Since the 2024-05-28 backend change the TV7 EPG for the
                # More4+1 lineup channel already carries the +1 times (verified
                # 2026-11-15 against published More4/More4+1 listings), so no
                # shift is applied any more - the old workaround double-shifted.

                if stopTime < cutoff:
                    skip = True
                    break

                programme.set("start", startTime.strftime(DATE_FORMAT))
                programme.set("stop", stopTime.strftime(DATE_FORMAT))
                continue
            elif key == 'channel':
                programme.set("channel",value['canonical_name'])
                lang = etree.SubElement(programme, "language")
                lang.text = value['language']
                continue
            elif key == 'title':
                title_elem = etree.SubElement(programme, "title")
                title_elem.set("lang", result['channel']['language'])
                title_elem.text = value
                continue
            elif key == 'sub_title':
                sub_title_elem = etree.SubElement(programme, "sub-title")
                sub_title_elem.set("lang", result['channel']['language'])
                sub_title_elem.text = value
            elif key == 'desc':
                desc_elem = etree.SubElement(programme, "desc")
                desc_elem.set("lang", result['channel']['language'])
                desc_elem.text = value
            elif key == 'categories' and value:
                for category_str in value:
                    category_elem = etree.SubElement(programme, "category")
                    category_elem.set("lang", result['channel']['language'])
                    category_elem.text = category_str
            elif key == 'country' and value:
                country_elem = etree.SubElement(programme, "country")
                country_elem.set("lang", result['channel']['language'])
                country_elem.text = value
            elif key == 'date' and value:
                date_elem = etree.SubElement(programme, "date")
                date_elem.text = str(value)
            elif key == 'icons' and value:
                for icon_url in value:
                    category_elem = etree.SubElement(programme, "icon")
                    category_elem.set("src", icon_url)
            elif key == 'credits' and value:
                credits_elem = etree.SubElement(programme, "credits")
                # Preserve the billing order within each role.
                for credit in sorted(value, key=lambda c: CREDIT_ORDER.get(
                        c['position'], len(CREDIT_ORDER))):
                    credit_elem = etree.SubElement(
                        credits_elem, credit['position'])
                    credit_elem.text = credit['name']
            elif key == 'rating' and value:
                rating_elem = etree.SubElement(programme, 'rating')
                if result.get('rating_system'):
                    rating_elem.set("system", result['rating_system'])
                etree.SubElement(rating_elem, 'value').text = value
            elif key == 'episode_num_system' and value:
                episode_num_elem = programme.find('episode-num')
                if episode_num_elem is None:
                    episode_num_elem = etree.SubElement(
                        programme, 'episode-num')
                episode_num_elem.set("system", value)
            elif key == 'episode_num' and value:
                episode_num_elem = programme.find('episode-num')
                if episode_num_elem is None:
                    episode_num_elem = etree.SubElement(
                        programme, 'episode-num')
                episode_num_elem.text = value
            elif key == 'premiere' and value:
                premiere_elem = etree.SubElement(programme, 'premiere')
                if not isinstance(value, (bool)):
                    premiere_elem.text = value
            elif key == 'subtitles' and value:
                subtitles_elem = etree.SubElement(programme, 'subtitles')
                if not isinstance(value, (bool)):
                    etree.SubElement(subtitles_elem, 'language').text = value
            elif key == 'star_rating' and value:
                star_rating_elem = etree.SubElement(programme, 'star-rating')
                etree.SubElement(star_rating_elem, 'value').text = value
        if skip:
            continue
        root_elem.append(programme)
        added = added + 1
    return added

def _file_age_in_seconds(pathname):
    return time.time() - os.path.getmtime(pathname)


def is_valid_json(myjson):
  try:
    json_object = json.loads(myjson)
  except ValueError as e:
    return False
  return True

downloadCount = 0


def _downloadFile(filename, url, paginated=False):
    global downloadCount
    results = []
    pages = 0
    try:
        while url:
            if downloadCount >= MAX_DOWNLOADS or pages >= MAX_PAGES:
                raise ValueError("download budget or page limit reached")
            if args['debug']:
                print("downloading ", url)
            downloadCount += 1
            pages += 1
            r = requests.get(url, allow_redirects=False, timeout=30)
            r.raise_for_status()
            if r.status_code >= 300:
                raise ValueError("unexpected HTTP redirect")
            data = r.json()
            if not isinstance(data, dict):
                raise ValueError("invalid response")
            time.sleep(1)
            if paginated:
                if not isinstance(data.get('results'), list) or 'next' not in data:
                    raise ValueError("invalid EPG page")
                results.extend(data['results'])
                url = data['next']
            else:
                url = None
        if paginated:
            data['results'] = results
            data['next'] = None
        with tempfile.NamedTemporaryFile(mode='w', dir=TMP_FOLDER, delete=False) as f:
            tempname = f.name
            try:
                json.dump(data, f)
            except Exception:
                os.unlink(tempname)
                raise
        try:
            os.chmod(tempname, 0o644)
            os.replace(tempname, filename)
        finally:
            if os.path.exists(tempname):
                os.unlink(tempname)
    except (requests.RequestException, ValueError, TypeError, KeyError) as e:
        print("Download failed for %s: %s" % (filename, e))


def _coverage(filename):
    try:
        with open(filename) as f:
            data = json.load(f)
        ends = [dateutil.parser.isoparse(p['timeslot']['upper']) for p in data['results']]
        return max(ends, default=datetime.min.replace(tzinfo=timezone.utc))
    except (OSError, ValueError, TypeError, KeyError):
        return datetime.min.replace(tzinfo=timezone.utc)


# @GET("allowed/")
# Call<AllowedResponse> allowed();
# curl "${BASE_URL}allowed/" > allowed.json
# TODO: Check allowed URL


######
# start building xmltv file
######

# URL found at https://www.init7.net/en/tv/channels/
url = 'https://api.init7.net/fiber7-tv-channels.v2.json?lang_order=en&streaming_type=all'
filename = os.path.join(TMP_FOLDER, 'fiber7-tv-channels.v2.json')
if not os.path.isfile(filename) or _file_age_in_seconds(filename) > MAX_FILE_AGE:
    _downloadFile(filename, url)
root = etree.Element("tv")
with open(filename) as json_file:
    channels_data = json.load(json_file)
    addChannels(root, channels_data['results'])
    cutoff = datetime.now(timezone.utc) - KEEP_PAST
    missing_epg = []
    # Spend the limited request budget on the channels with the least coverage first.
    now = datetime.now(timezone.utc)
    channels = channels_data['results']
    def cache_path(channel):
        return os.path.join(TMP_FOLDER, 'getEPG-'+channel['pk']+'.json')

    candidates = []
    for channel in channels:
        filename = cache_path(channel)
        coverage = _coverage(filename)
        age = _file_age_in_seconds(filename) if os.path.isfile(filename) else float('inf')
        if age > MAX_FILE_AGE or (coverage < now + MIN_COVERAGE and age >= MIN_REFRESH_AGE):
            # A recently refreshed channel must not starve other expired caches.
            last_refresh = datetime.fromtimestamp(os.path.getmtime(filename), timezone.utc) if os.path.isfile(filename) else coverage
            candidates.append((max(coverage, last_refresh), channel))
    for coverage, channel in sorted(candidates, key=lambda item: item[0]):
        if downloadCount >= MAX_DOWNLOADS:
            break
        url = BASE_URL+"epg/?channel="+channel['pk']+"&limit=999"
        _downloadFile(cache_path(channel), url, paginated=True)

    for channel in channels:
        filename = cache_path(channel)
        if not os.path.isfile(filename):
            continue
        with open(filename) as json_file:

            try:
                programme_data = json.load(json_file)

                if 'results' in programme_data:
                    programme_cnt = addProgrammes(root, programme_data['results'], cutoff)
                    if(programme_cnt == 0 and args['debug']):
                        print("No EPG data for "+channel['name'])
                        missing_epg.append(channel['name'])
                else:
                    if args['debug']:
                        print(programme_data)
            except json.JSONDecodeError as e:
                if args['debug']:
                    print(filename + " parsing error: ")
                    print(e)
                    print("deleting file...")
                    os.remove(filename)

    # Drop cached EPG for channels that are no longer in the lineup.
    current_caches = {'getEPG-'+c['pk']+'.json' for c in channels_data['results']}
    for cache_file in os.listdir(TMP_FOLDER):
        if cache_file.startswith('getEPG-') and cache_file not in current_caches:
            if args['debug']:
                print("Removing stale cache file "+cache_file)
            os.remove(os.path.join(TMP_FOLDER, cache_file))

    if args['debug']:
        missing_epg.sort(key=str.casefold)
        print("Fetching EPG done. Total %d channels, %d channels missing EPG: %s"%(len(channels_data['results']),len(missing_epg), ", ".join(missing_epg)))
    
    doctype = '<!DOCTYPE tv SYSTEM "https://github.com/XMLTV/xmltv/raw/master/xmltv.dtd">'
    document_str = etree.tostring(
        root, pretty_print=True, xml_declaration=True, encoding="UTF-8", doctype=doctype)

    xmltv_file = os.path.join(TMP_FOLDER, 'init7-xmltv' + ".xml")
    with open(xmltv_file, 'wb') as f:
        f.write(document_str)

    if os.path.exists(TVH_XMLTV_SOCKET):
        if S_ISSOCK(os.stat(TVH_XMLTV_SOCKET).st_mode):
            if args['debug']:
                print("Socket exists")
                
            sock = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)

            try:
                # Connect to server and send data
                if args['debug']:
                    print ("Attempting connection")
                sock.connect(TVH_XMLTV_SOCKET)
                if args['debug']:
                    print ("Sending XMLTV string")

                with open(xmltv_file, 'r') as fin:
                     sock.sendall(fin.read().encode())
                if args['debug']:
                    print( "XMLTV sent")

            finally:
                sock.close()
        else: 
            if args['debug']:
                print("XML Socket file exists but isn't socket")
    else:
        if args['debug']:
            print("XML Socket file doesn't exist")
        else:
            with open(xmltv_file, 'r') as fin:
                print(fin.read())
        
