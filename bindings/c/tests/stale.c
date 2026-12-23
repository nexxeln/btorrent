/* What libtorrent's C library cannot take: calls from several threads while the session closes, and
   sessions, torrents and alerts that are gone. Prints one line when all of it was answered. */
#include <libtorrent.h>
#include <pthread.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <unistd.h>

#define THREADS 6

static struct libtorrent_session* ses;
static int stop = 0;
static struct libtorrent_alert const* shared[THREADS][16];

static void check(int ok, char const* what)
{
	if (ok) return;
	fprintf(stderr, "wrong: %s\n", what);
	exit(1);
}

static void read_alert(struct libtorrent_alert const* a)
{
	char msg[64];
	memset(msg, 'x', sizeof(msg));
	int count = 0;
	alert_message(a, msg, sizeof(msg));
	check(memchr(msg, 0, sizeof(msg)) != NULL, "a message without an end");
	alert_type(a);
	alert_category(a);
	alert_timestamp(a);
	alert_torrent_handle(a);
	int64_t const* counters = alert_stats_counters(a, &count);
	check(counters == NULL || count > 0, "counters");
}

static void* work(void* arg)
{
	int const me = (int)(intptr_t)arg;
	char hash[21];
	char path[64];
	snprintf(path, sizeof(path), "folder%d", me);
	for (int round = 0; !__atomic_load_n(&stop, __ATOMIC_ACQUIRE); ++round)
	{
		snprintf(hash, sizeof(hash), "%02d%018d", me, round % 5);
		int const t = session_add_torrent(ses, TOR_INFOHASH, hash, TOR_SAVE_PATH, path, TOR_FLAGS, TF_PAUSED, TAG_END);
		struct torrent_status st;
		int value = 0;
		int size = sizeof(value);
		if (t >= 0)
		{
			torrent_get_status(t, &st, sizeof(st));
			torrent_set_settings(t, TSET_UPLOAD_RATE_LIMIT, 1000 + me, TAG_END);
			torrent_get_setting(t, TSET_UPLOAD_RATE_LIMIT, &value, &size);
		}
		session_set_settings(ses, SET_CONNECTIONS_LIMIT, 50 + me, SET_USER_AGENT, "one of many", TAG_END);
		session_get_setting(ses, SET_CONNECTIONS_LIMIT, &value, &size);
		int n = 16;
		if (session_pop_alerts(ses, shared[me], &n) != 0) n = 0;
		for (int i = 0; i < n; ++i) read_alert(shared[me][i]);
		/* another thread's, which are gone as often as not */
		read_alert(shared[(me + 1) % THREADS][round % 16]);
		if (round % 3 == 0) session_remove_torrent(ses, t, 0);
		if (round % 3 == 0) check(torrent_get_status(t, &st, sizeof(st)) == -1, "a torrent that was removed");
	}
	return NULL;
}

static struct libtorrent_session* begin(void)
{
	return session_create(SET_LISTEN_INTERFACES, "127.0.0.1:0", SET_ENABLE_DHT, 0, SET_ENABLE_LSD, 0, SET_ENABLE_UPNP, 0,
		SET_ENABLE_NATPMP, 0, SET_ALERT_MASK, CAT_STATUS | CAT_ERROR, TAG_END);
}

int main(void)
{
	for (int round = 0; round < 3; ++round)
	{
		pthread_t threads[THREADS];
		ses = begin();
		check(ses != NULL, "no session");
		__atomic_store_n(&stop, 0, __ATOMIC_RELEASE);
		for (int i = 0; i < THREADS; ++i) pthread_create(&threads[i], NULL, &work, (void*)(intptr_t)i);
		usleep(400000);
		session_close(ses);
		usleep(50000);
		__atomic_store_n(&stop, 1, __ATOMIC_RELEASE);
		for (int i = 0; i < THREADS; ++i) pthread_join(threads[i], NULL);
	}

	/* Everything of a session that is closed, twice. */
	struct libtorrent_session* s = begin();
	int const t = session_add_torrent(s, TOR_INFOHASH, "abcdefghijklmnopqrst", TOR_SAVE_PATH, ".", TAG_END);
	check(t >= 0, "adding");
	struct libtorrent_alert const* alerts[16];
	int n = 16;
	check(session_pop_alerts(s, alerts, &n) == 0 && n > 0, "alerts");
	struct libtorrent_alert const* const old = alerts[0];
	check(alert_type(old) >= 0, "an alert");
	n = 16;
	session_pop_alerts(s, alerts, &n);
	check(alert_type(old) == -1, "an alert of the batch before");
	session_close(s);
	session_close(s);
	struct torrent_status st;
	int value = 0;
	int size = sizeof(value);
	n = 16;
	check(torrent_get_status(t, &st, sizeof(st)) == -1, "a torrent of a closed session");
	check(torrent_set_settings(t, TSET_FLAGS, 0, TAG_END) == -1, "settings of such a torrent");
	check(session_add_torrent(s, TOR_INFOHASH, "abcdefghijklmnopqrst", TOR_SAVE_PATH, ".", TAG_END) == -1, "adding to a closed session");
	check(session_pop_alerts(s, alerts, &n) == -1, "alerts of a closed session");
	check(session_get_setting(s, SET_CONNECTIONS_LIMIT, &value, &size) == -1, "a setting of a closed session");
	check(session_set_settings(s, SET_CONNECTIONS_LIMIT, 5, TAG_END) == -1, "settings of a closed session");
	session_remove_torrent(s, t, 0);
	read_alert(old);

	/* Numbers nobody was given, and torrents and alerts in place of sessions. */
	for (uint64_t i = 1; i != 0; i <<= 1)
	{
		struct libtorrent_session* const made_up = (struct libtorrent_session*)(uintptr_t)i;
		read_alert((struct libtorrent_alert const*)(uintptr_t)i);
		check(session_get_setting(made_up, SET_CONNECTIONS_LIMIT, &value, &size) == -1, "a made-up session");
		session_close(made_up);
	}
	session_close((struct libtorrent_session*)old);
	check(session_get_setting(NULL, SET_CONNECTIONS_LIMIT, &value, &size) == -1, "no session");
	check(session_get_setting(s, SET_CONNECTIONS_LIMIT, NULL, NULL) == -1, "no room");
	check(torrent_get_status(t, NULL, sizeof(st)) == -1, "no status");
	check(find_metric_idx(NULL) == -1, "no metric");
	check(alert_message(old, NULL, 5) == -1, "no message");
	printf("all of it was answered\n");
	return 0;
}
