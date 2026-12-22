# Tasks: media-home

Requirement numbers in brackets. A living area spec: the history of the area,
no open tasks. New work is an issue on the board, and a change spec when it
needs one ([README](../README.md)).

## Done

- [x] 1. Two TRaSH quality profiles via recyclarr; recyclarr 8 config. [1.1] (#355, #299)
- [x] 2. Prefer x264 and 5.1+ audio on top of TRaSH. [1.2] (#377)
- [x] 3. *arr apps wait for their database and restart on loss. (#328)
- [x] 4. Indexer policy and its check script; freeleech-only automatic grabs
      on private trackers; IPTorrents kept disabled. [2.1] (#362, #436, #459)
- [x] 5. Keep private-tracker torrents seeding. [2.2] (#438)
- [x] 6. Plex Watchlist import lists in Sonarr and Radarr. [1.4] (#439, #440)
- [x] 7. Bazarr with FR and EN subtitles. [1.3] (#433, #437)
- [x] 8. Keycloak SSO in front of the admin UIs; API-key requests skip it;
      qBittorrent 5.2 login fix. [3.1, 3.2] (#442, #445, #443)
- [x] 9. Audiobookshelf, Calibre-Web Automated, LazyLibrarian; the library as
      an inline NFS volume. [4] (#358, #369, #371, #367)
- [x] 10. Home Assistant with a Postgres recorder; Mosquitto with auth;
      Zigbee2MQTT scaled to 0. [5.1, 5.3, 5.4] (#385, #411, #414, #418, #426)
- [x] 11. Keycloak login for Home Assistant; reverse-proxy config in its
      store. [5.2] (#416, #420)
- [x] 12. Home Assistant metrics and the Home dashboard; home-automation docs.
      [5.5] (#417, #422)
- [x] 13. Page when Prowlarr indexers fail for 6 hours. [2.3] (#484)
- [x] 14. Remove the dead Prowlarr indexers from the expected set. [2.1] (#502)
- [x] 21. Subtitle policy: profiles `en-fr`, `en-fr-es`, `kids-fr`,
      `kids-fr-es`; auto tags `orig-es` and `kids-fr-es`; profiles set on
      every existing title; text over image subtitles; free providers; the
      nightly wanted search. [6.1-6.7] (#518)
- [x] 22. Backfill: a full subtitle re-index, then one wanted search over the
      whole library (`bazarr-nightly-backfill`). [6.4, 6.7]
- [x] 23. Subtitle coverage per language on the Usage dashboard. [6.8] (#518)
- [x] 24. Paperless as the home for documents, change spec
      [paperless-documents](https://github.com/ned-si/homelab/tree/0d44060c64e0a4d6f20104ff68fa4fcdfd062937/.kiro/specs/paperless-documents/): settings, taxonomy as
      code, access, the consistent backup with the export, the restore
      test, the ingest canary, the import script, the mail import off.
      [7.1-7.6, 7.12-7.14] (#1009, #1014, #1035, #1016, #1054, #1080, #1091, #1092,
      #1094; the import batches are #1093)
- [x] 25. Jamulus for playing music together, change spec
      [self-hosted-jamulus](https://github.com/ned-si/homelab/tree/30be3b22c3c303072d3a09702aeb3a8ac1de3e01/.kiro/specs/self-hosted-jamulus/): our signed image
      from the upstream .deb, the hardened app on `192.168.1.202` UDP
      41124, the probe and `JamulusDown`, the DNS name, the pentest scope
      and threat model, the docs. [10] (#1713, #1720, #1723, #1729, #1734,
      #1745)
- [x] 26. qBittorrent preferences as code, stale downloads removed and
      searched again, the stuck-queue and stale-cleanup review alerts,
      change spec
      [qbittorrent-config-and-cleanup](https://github.com/ned-si/homelab/tree/30be3b22c3c303072d3a09702aeb3a8ac1de3e01/.kiro/specs/qbittorrent-config-and-cleanup/).
      [8] (#2269, #2276, #2286)
- [x] 27. Blocked imports: the cleanup's import pass, shipped with its
      actions off, checked by a dry run on live data on 2026-12-08, then
      turned on; the review alert `QBittorrentImportReview`, change spec
      [import-blocked-downloads](https://github.com/ned-si/homelab/tree/e413ffa8a54e30e17bbeb8e56380ad9e0cee21cf/.kiro/specs/import-blocked-downloads/).
      [9] (#2352, #2360)
- [x] 28. Paperless for household, relatives and friends, a private space
      each: the group `members`, owner-aware household passes, the
      ownerless count, the isolation check, the gate opened (change spec
      [paperless-personal-spaces](https://github.com/ned-si/homelab/tree/0d44060c64e0a4d6f20104ff68fa4fcdfd062937/.kiro/specs/paperless-personal-spaces/)).
      [7.3, 7.7-7.11] (#2108, #2111, #2114)
- [x] 29. Solar and grid energy in Home Assistant: the solar bridge's
      firmware as code with its build script and CI job, the egress rule,
      the Energy dashboard from git, the recorder exclusions, the review
      alerts and recording rules, then the ready-made grid reader; the
      hardware in #2005 and #2006, change spec
      [ha-solar-energy](https://github.com/ned-si/homelab/tree/30be3b22c3c303072d3a09702aeb3a8ac1de3e01/.kiro/specs/ha-solar-energy/).
      [5.6-5.12] (#2010, #2015, #2018, #2020, #2110)

- [x] 30. Plex for friends and Seerr for their requests: the invite
      script, Seerr hidden on the public pages, the app with its database
      and backups, its settings as code, the remote-stream cap, the public
      route, the probe, SLO and enforcement, the docs; no invitation sent
      by default (change spec
      [friends-media-requests](https://github.com/ned-si/homelab/tree/70b0436e6b40f154f5545ea30bca3e9a35492867/.kiro/specs/friends-media-requests/),
      #731 superseded by #1949). [11.1-11.9] (#1969, #1970, #1972, #2014,
      #1975, #1973, #1998, #2047)
## Moved to the backlog (2026-10-26)

- 15. Moved to the backlog: #728 (Zigbee2MQTT to one replica).
- 16. Moved to the backlog: #729 (Frigate NVR for the cameras).
- 17. Not a task: devices are added as they arrive ([home-automation.md](../../../docs/home-automation.md)).
- 18. Moved to the backlog: #730 (Jellyfin on Keycloak SSO).
- 19. Moved to the backlog: #731 (Seerr as the media request front door).
- 20. Moved to the backlog: #732 (Paperless as the home for all documents).
