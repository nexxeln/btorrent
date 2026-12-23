/* Calls everything in libtorrent.h and prints what comes back. Built against libtorrent's own C library it
   prints calls.txt, and ours has to print the same. Run it in an empty folder. */
#include <libtorrent.h>
#include <libtorrent_alerts.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <unistd.h>

#define SEEN 200

/* "hello" as one piece. */
static char const hello[] =
	"d7:comment5:words4:infod6:lengthi5e4:name9:hello.txt12:piece lengthi16384e6:pieces20:"
	"\xaa\xf4\xc6\x1d\xdc\xc5\xe8\xa2\xda\xbe\xde\x0f\x3b\x48\x2c\xd9\xae\xa9\x43\x4d" "ee";
static int const hello_size = sizeof(hello) - 1;

static char lines[SEEN][400];
static int num_lines = 0;

static int by_words(void const* a, void const* b) { return strcmp((char const*)a, (char const*)b); }

/* The torrents, in the order they were added. */
static int torrents[3] = {-2, -2, -2};

static char const* which(int t)
{
	return t < 0 ? "none" : t == torrents[0] ? "seed" : t == torrents[1] ? "magnet" : t == torrents[2] ? "hash" : "other";
}

/* Alerts come in an order that depends on timing, so each kind is kept once and they are printed sorted. */
static void collect(struct libtorrent_session* s)
{
	struct libtorrent_alert const* alerts[400];
	int n = 400;
	int const ret = session_pop_alerts(s, alerts, &n);
	if (ret != 0) printf("session_pop_alerts: %d\n", ret);
	for (int i = 0; i < n && num_lines < SEEN; ++i)
	{
		char msg[300];
		char line[400];
		int count = -7;
		int const t = alert_torrent_handle(alerts[i]);
		int64_t const* counters = alert_stats_counters(alerts[i], &count);
		alert_message(alerts[i], msg, sizeof(msg));
		if (alert_type(alerts[i]) == ALERT_LISTEN_SUCCEEDED) strcpy(msg, "(has a port)");
		/* libtorrent looks the hash up when it is asked for the message, and has only dashes once the torrent is gone. */
		if (alert_type(alerts[i]) == ALERT_CACHE_FLUSHED && strcmp(msg, "------") == 0) strcpy(msg, "616263");
		snprintf(line, sizeof(line), "%d category %u torrent %s stats %s %d time %d: %s", alert_type(alerts[i])
			, alert_category(alerts[i]), which(t)
			, counters ? "some" : "none", count, alert_timestamp(alerts[i]) > 0, msg);
		int j = 0;
		while (j < num_lines && strcmp(lines[j], line) != 0) ++j;
		if (j == num_lines) strcpy(lines[num_lines++], line);
	}
}

static int has_seen(char const* start)
{
	for (int i = 0; i < num_lines; ++i)
		if (strncmp(lines[i], start, strlen(start)) == 0) return 1;
	return 0;
}

static void print_alerts(char const* title)
{
	qsort(lines, num_lines, sizeof(lines[0]), &by_words);
	printf("alerts %s\n", title);
	for (int i = 0; i < num_lines; ++i) printf("  %s\n", lines[i]);
	num_lines = 0;
}

static void print_status(char const* title, int t)
{
	struct torrent_status s;
	memset(&s, 0x55, sizeof(s));
	int const ret = torrent_get_status(t, &s, sizeof(s));
	printf("status %s: %d\n", title, ret);
	if (ret != 0) return;
	printf("  state %d progress %g error '%s' next_announce %d tracker '%s'\n", s.state, s.progress, s.error, s.next_announce, s.current_tracker);
	printf("  total %lld %lld payload %lld %lld failed %lld redundant %lld\n", s.total_download, s.total_upload, s.total_payload_download, s.total_payload_upload, s.total_failed_bytes, s.total_redundant_bytes);
	printf("  rates %g %g %g %g\n", s.download_rate, s.upload_rate, s.download_payload_rate, s.upload_payload_rate);
	printf("  seeds %d peers %d complete %d incomplete %d list %d %d candidates %d\n", s.num_seeds, s.num_peers, s.num_complete, s.num_incomplete, s.list_seeds, s.list_peers, s.connect_candidates);
	printf("  pieces %d done %lld wanted %lld of %lld copies %g block %d\n", s.num_pieces, s.total_done, s.total_wanted_done, s.total_wanted, s.distributed_copies, s.block_size);
	printf("  uploads %d connections %d limits %d %d queues %d %d all time %lld %lld incoming %d\n", s.num_uploads, s.num_connections, s.uploads_limit, s.connections_limit, s.up_bandwidth_queue, s.down_bandwidth_queue, s.all_time_upload, s.all_time_download, s.has_incoming);
}

static void print_number(struct libtorrent_session* s, char const* name, int tag)
{
	int value = -99;
	int size = sizeof(value);
	int const ret = session_get_setting(s, tag, &value, &size);
	printf("%s: %d value %d size %d\n", name, ret, value, size);
}

static void print_words(struct libtorrent_session* s, char const* name, int tag, int room)
{
	char value[200] = "untouched";
	int size = room;
	int const ret = session_get_setting(s, tag, value, &size);
	printf("%s with room for %d: %d value '%s' size %d\n", name, room, ret, value, size);
}

static void print_torrent(char const* name, int t, int tag)
{
	int value = -99;
	int size = sizeof(value);
	int const ret = torrent_get_setting(t, tag, &value, &size);
	printf("torrent %s: %d value %d size %d\n", name, ret, value, size);
}

/* What the tests wait for on this torrent. */
static int wait_for(struct libtorrent_session* s, int t, enum state_t state)
{
	struct torrent_status st;
	for (int i = 0; i < 1000; ++i)
	{
		collect(s);
		if (torrent_get_status(t, &st, sizeof(st)) == 0 && st.state == state) return 1;
		usleep(10000);
	}
	return 0;
}

int main(void)
{
	setvbuf(stdout, NULL, _IOLBF, 0);
	struct libtorrent_session* s = session_create(
		SET_LISTEN_INTERFACES, "127.0.0.1:0",
		SET_ENABLE_DHT, 0, SET_ENABLE_LSD, 0, SET_ENABLE_UPNP, 0, SET_ENABLE_NATPMP, 0,
		SET_USER_AGENT, "a C program",
		SET_CONNECTIONS_LIMIT, 77,
		SET_ALERT_MASK, CAT_ERROR | CAT_STORAGE | CAT_STATUS,
		TAG_END);
	printf("session %d\n", s != NULL);

	print_words(s, "user_agent", SET_USER_AGENT, 200);
	print_words(s, "user_agent", SET_USER_AGENT, 12);
	print_words(s, "user_agent", SET_USER_AGENT, 11);
	print_words(s, "announce_ip", SET_ANNOUNCE_IP, 1);
	print_words(s, "announce_ip", SET_ANNOUNCE_IP, 0);
	print_number(s, "enable_dht", SET_ENABLE_DHT);
	print_number(s, "enable_outgoing_utp", SET_ENABLE_OUTGOING_UTP);
	print_number(s, "connections_limit", SET_CONNECTIONS_LIMIT);
	print_number(s, "alert_mask", SET_ALERT_MASK);
	print_number(s, "max_webtorrent_offers", SET_MAX_WEBTORRENT_OFFERS);
	print_number(s, "unknown", 0x7000);
	{
		short little = 5;
		int size = sizeof(little);
		printf("too small: %d", session_get_setting(s, SET_CONNECTIONS_LIMIT, &little, &size));
		printf(" value %d size %d\n", little, size);
	}
	printf("set: %d\n", session_set_settings(s, SET_CONNECTIONS_LIMIT, 88, SET_USER_AGENT, "another", SET_AUTO_SEQUENTIAL, 0, TAG_END));
	print_number(s, "connections_limit", SET_CONNECTIONS_LIMIT);
	print_number(s, "auto_sequential", SET_AUTO_SEQUENTIAL);
	print_words(s, "user_agent", SET_USER_AGENT, 200);

	printf("metrics %d %d %d\n", find_metric_idx("net.recv_bytes") >= 0, find_metric_idx("nope"), find_metric_idx(""));

	/* What is not a torrent. */
	printf("nothing %d\n", session_add_torrent(s, TAG_END));
	printf("no save path %d\n", session_add_torrent(s, TOR_TORRENT, hello, TOR_TORRENT_SIZE, hello_size, TAG_END));
	printf("bad magnet %d\n", session_add_torrent(s, TOR_MAGNETLINK, "magnet:?", TOR_SAVE_PATH, ".", TAG_END));

	FILE* f = fopen("hello.txt", "wb");
	fwrite("hello", 1, 5, f);
	fclose(f);
	f = fopen("hello.torrent", "wb");
	fwrite(hello, 1, hello_size, f);
	fclose(f);

	int const seed = session_add_torrent(s, TOR_FILENAME, "hello.torrent", TOR_SAVE_PATH, ".", TOR_FLAGS, 0, TAG_END);
	torrents[0] = seed;
	printf("file %d\n", seed >= 0);
	printf("again %d\n", session_add_torrent(s, TOR_TORRENT_SIZE, hello_size, TOR_TORRENT, hello, TOR_SAVE_PATH, ".", TOR_FLAGS, 0, TAG_END) == seed);
	printf("as an error %d\n", session_add_torrent(s, TOR_TORRENT, hello, TOR_TORRENT_SIZE, hello_size, TOR_SAVE_PATH, ".", TOR_FLAGS, TF_DUPLICATE_IS_ERROR, TAG_END));
	printf("seeds %d\n", wait_for(s, seed, seeding));
	print_status("seed", seed);

	int const magnet = session_add_torrent(s,
		TOR_MAGNETLINK, "magnet:?xt=urn:btih:0101010101010101010101010101010101010101&dn=wanted",
		TOR_SAVE_PATH, "magnet", TOR_FLAGS, TF_PAUSED, TOR_STORAGE_MODE, SM_ALLOCATE, TOR_USER_DATA, &f, TAG_END);
	torrents[1] = magnet;
	printf("magnet %d %d\n", magnet >= 0, magnet != seed);
	wait_for(s, magnet, downloading_metadata);
	print_status("magnet", magnet);

	int const hash = session_add_torrent(s, TOR_INFOHASH, "abcdefghijklmnopqrst", TOR_NAME, "named", TOR_SAVE_PATH, "hash",
		TOR_FLAGS, TF_PAUSED | TF_SEQUENTIAL_DOWNLOAD, TOR_TRACKER_URL, "http://127.0.0.1:1/announce", TAG_END);
	torrents[2] = hash;
	printf("hash %d\n", hash >= 0 && hash != magnet && hash != seed);

	int const all[] = {TSET_UPLOAD_RATE_LIMIT, TSET_DOWNLOAD_RATE_LIMIT, TSET_MAX_UPLOAD_SLOTS, TSET_MAX_CONNECTIONS, TSET_FLAGS, TSET_FLAGS_MASK, 0x500};
	char const* names[] = {"upload limit", "download limit", "upload slots", "connections", "flags", "mask", "unknown"};
	for (int i = 0; i < 7; ++i) print_torrent(names[i], hash, all[i]);
	printf("set %d\n", torrent_set_settings(hash, TSET_UPLOAD_RATE_LIMIT, 5000, TSET_DOWNLOAD_RATE_LIMIT, 6000, TSET_MAX_UPLOAD_SLOTS, 7, TSET_MAX_CONNECTIONS, 8,
		TSET_FLAGS, TF_DISABLE_PEX, TSET_FLAGS_MASK, TF_DISABLE_PEX | TF_SEQUENTIAL_DOWNLOAD, TAG_END));
	for (int i = 0; i < 7; ++i) print_torrent(names[i], hash, all[i]);
	printf("set %d\n", torrent_set_settings(hash, TSET_FLAGS, TF_PAUSED, 0x500, &f, TSET_UPLOAD_RATE_LIMIT, -1, TSET_MAX_UPLOAD_SLOTS, -1, TAG_END));
	for (int i = 0; i < 7; ++i) print_torrent(names[i], hash, all[i]);
	print_torrent("bad handle", -1, TSET_FLAGS);
	print_torrent("bad handle", 1 << 30, TSET_FLAGS);
	printf("set on nothing %d\n", torrent_set_settings(1 << 30, TSET_FLAGS, 0, TAG_END));

	struct torrent_status st;
	printf("wrong size %d\n", torrent_get_status(seed, &st, sizeof(st) - 1));
	print_status("nothing", -1);
	/* The files are written out a moment after the torrent is done. */
	for (int i = 0; i < 1000 && !has_seen("58 "); ++i)
	{
		usleep(10000);
		collect(s);
	}
	collect(s);
	print_alerts("so far");

	/* Alerts with little room and with none. */
	int none = 0;
	struct libtorrent_alert const* one[1];
	printf("no room %d", session_pop_alerts(s, one, &none));
	none = -1;
	printf(" %d %d\n", session_pop_alerts(s, one, &none), session_pop_alerts(s, one, NULL));

	session_remove_torrent(s, hash, 0);
	print_status("removed", hash);
	print_torrent("removed", hash, TSET_FLAGS);
	session_remove_torrent(s, hash, 0);
	session_remove_torrent(s, seed, RF_DELETE_FILES);
	for (int i = 0; i < 500 && access("hello.txt", F_OK) == 0; ++i) usleep(10000);
	printf("file is there %d\n", access("hello.txt", F_OK) == 0);
	usleep(300000);
	collect(s);
	print_alerts("after removing");
	print_status("magnet", magnet);

	session_close(s);
	print_status("closed", magnet);
	session_close(NULL);
	printf("done\n");
	return 0;
}
