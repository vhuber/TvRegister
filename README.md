# TvRegister

Une page web qui liste les **films et séries que vous pouvez copier** pour votre usage personnel (copie privée) :

| Onglet | Contenu | Statut |
|---|---|---|
| Films en replay | Catalogues cinéma d'Arte et de france.tv | **copiable** (vérifié par yt-dlp, sans DRM), DRM, ou à vérifier |
| Séries en replay | Collections Arte (`RC-…`) et programmes france.tv | bouton **Prendre la série** (tous les épisodes disponibles) |
| Programme TV | Films et séries des 7 prochains jours (guide XMLTV) | **copiable maintenant** (déjà en replay), **replay attendu** (Arte / France TV), **enregistrable à la diffusion** (flux Freebox), non disponible |
| File | Copies et enregistrements | en attente, planifié, en cours, fait, erreur |
| Suivis | Titres suivis | copie automatique des nouveaux replays et enregistrement des diffusions Freebox |

« Suivre » une série = règle permanente : à chaque rafraîchissement (toutes les 6 h), les nouveaux épisodes en replay sont copiés et les diffusions sur une chaîne lisible par la Freebox sont planifiées.

## Mode « courses »

Onglet **Courses** (page d'accueil) : les films des 7 prochains jours, regroupés par jour, avec affiche, note, chaîne,
heure et statut. Vous cochez **Je le veux**, TvRegister fait le reste :

1. **replay sans DRM déjà en ligne** → copie immédiate (meilleure qualité, sans pub) ;
2. **Arte, France 2/3/4/5** → attente du replay (`REPLAY_WAIT_DAYS`, 3 jours) ; la diffusion est enregistrée
   sur la Freebox en secours et supprimée si le replay arrive ;
3. **autre chaîne lisible par la Freebox** → enregistrement (5 min avant, 15 min après), puis
   **Comskip** repère les écrans publicitaires (disparition du logo, noirs, silences) et propose les parties à garder.

Onglet **Mes commandes** : à valider, en cours, en erreur, terminés. Pour chaque film à valider, une vignette au
début et à la fin de chaque partie gardée ; corrigez les heures si besoin, puis **Couper**. La coupe se fait sans
réencodage (précision : une image clé, 1 à 2 s) et produit `Films/Titre (Année)/Titre (Année).mkv`.
L'enregistrement brut est gardé `KEEP_RAW_DAYS` (7) jours. `AUTO_CUT=1` coupe sans validation.

Un conflit est signalé quand plus de `FREEBOX_MAX_STREAMS` enregistrements se chevauchent.

## Installation sur le Synology (DSM 7.2, Container Manager)

1. Créez les dossiers (File Station ou SSH) et donnez-les à l'utilisateur 1026 :
   ```sh
   sudo mkdir -p /volume1/docker/tvregister /volume1/video/Films /volume1/video/Series /volume1/video/Enregistrements
   sudo chown -R 1026:100 /volume1/docker/tvregister /volume1/video/Films /volume1/video/Series /volume1/video/Enregistrements
   ```
2. Copiez le dépôt dans `/volume1/docker/tvregister-src` (ou `git clone`).
3. Container Manager → Projet → Créer → chemin `/volume1/docker/tvregister-src`, source « docker-compose.yml existant ». Adaptez les volumes si vos dossiers diffèrent.
4. Ouvrez `http://<ip-du-nas>:8090`. Le premier passage (catalogues + guide + vérifications) prend quelques minutes.

`network_mode: host` est nécessaire pour recevoir le flux RTSP/UDP de la Freebox.

## Réglages (variables d'environnement)

| Variable | Défaut | Rôle |
|---|---|---|
| `COPY_MODE` | `ytdlp` | `ytdlp` : ce conteneur télécharge ; `file` : ajout de l'URL à `/data/a_copier.txt` sans téléchargement |
| `XMLTV_URL` | `https://xmltvfr.fr/xmltv/xmltv_tnt.xml.gz` | guide TV (xml, gz ou zip) |
| `GUIDE_DAYS` | `7` | horizon du programme |
| `REPLAY_CHANNELS` | Arte, France 2/3/4/5, franceinfo | chaînes dont le replay est attendu sans DRM |
| `FREEBOX_PLAYLIST` | `http://mafreebox.freebox.fr/freeboxtv/playlist.m3u` | flux Freebox |
| `RECORD_MARGIN_BEFORE` / `AFTER` | `5` / `15` min | marges d'enregistrement |
| `RECORDER_ENABLED` | `1` | enregistrements Freebox |
| `REFRESH_HOURS` | `6` | fréquence de rafraîchissement |
| `VERIFY_MAX` | `60` | vérifications yt-dlp par passage (évite de surcharger les sites) |
| `TMDB_TOKEN` (ou `TMDB_API_KEY`) | vide | notes et affiches TMDb ; sans clé, la page fonctionne sans elles |
| `OMDB_API_KEY` | vide | facultatif : notes IMDb et Rotten Tomatoes (OMDb, 1 000 requêtes/jour en gratuit) |
| `RATINGS_MAX` | `400` | recherches TMDb par rafraîchissement |
| `FREEBOX_MAX_STREAMS` | `2` | enregistrements Freebox simultanés avant alerte de conflit |
| `REPLAY_WAIT_DAYS` | `3` | attente du replay (Arte, France TV) avant d'utiliser l'enregistrement |
| `AUTO_CUT` | `0` | `1` : coupe la pub sans validation |
| `KEEP_RAW_DAYS` | `7` | conservation de l'enregistrement brut après la coupe |
| `RECORD_TAIL_EXTRA` | `5` | minutes gardées après la fin annoncée (avant ajustement) |
| `YTDLP_FORMAT` | `bv*[height<=1080]+mergeall[vcodec=none][acodec!=none]/…` | qualité ; **toutes les pistes audio** sont gardées (VF en premier, audiodescription en dernier), avec leur langue |
| `FILMS_DIR`, `SERIES_DIR`, `RECORD_DIR` | `/films`, `/series`, `/enregistrements` | rangement |

Rangement : `Films/Titre (Année)/Titre (Année).mkv`, `Series/Nom/Saison N/Épisode [id].mkv`, `Enregistrements/Titre/Titre AAAA-MM-JJ HHhMM.ts`.

## Contrôle du son

Après chaque copie replay, TvRegister mesure le volume de chaque piste audio sur trois extraits (10 %, 50 %, 80 %).
Si aucune piste ne dépasse −60 dB, la copie passe en erreur « son muet » (avec les formats choisis par yt-dlp) et est
retirée de l'archive yt-dlp, pour qu'une relance retélécharge réellement.

## Notes et affiches

Source : [TMDb](https://www.themoviedb.org/), gratuite pour un usage personnel non commercial, avec mention obligatoire
(en bas de page). Note sur 10 et nombre de votes, affiche et résumé en français. En option, OMDb ajoute les notes IMDb et
Rotten Tomatoes.

Obtenir le jeton : créer un compte sur themoviedb.org → Paramètres → API → demander une clé (usage personnel),
puis copier le « jeton d'accès en lecture à l'API » dans `TMDB_TOKEN`. OMDb : clé gratuite sur omdbapi.com.

Les résultats sont mis en cache dans SQLite (notes relues tous les 30 jours, titres introuvables retentés après 7 jours).
Quand le titre trouvé ne correspond ni par le nom ni par l'année, aucune note n'est affichée plutôt qu'une note fausse.
Les pages Replay et Programme TV se trient par note et se filtrent (« note ≥ 7 »).

## Points fragiles (hypothèses)

- **Arte** : l'API `www.arte.tv/api/rproxy/emac/v4/fr/web/pages/{CINEMA,SER}/` utilisée par le site n'est pas documentée. En cas d'échec, repli sur les liens des pages HTML.
- **france.tv** : catalogue lu dans les liens des pages `/films/` et `/series-et-fictions/` ; titres parfois approximatifs jusqu'à la vérification. Une partie des films france.tv est sous DRM : ils apparaissent en « DRM » et ne sont pas copiables.
- **Guide XMLTV** : la catégorie (« Film », « Série »…) vient de la source ; le rapprochement guide ↔ replay se fait par titre normalisé.
- **Freebox** : seules les chaînes présentes et non chiffrées dans la playlist sont enregistrables ; à vérifier en ouvrant la playlist dans VLC. Les enregistrements contiennent publicités et marges.
- **Comskip** : fiabilité estimée à 85–95 % des écrans pub sur les chaînes dont le logo disparaît pendant la pub
  (TF1, M6, W9…) ; réglages dans `app/comskip.ini`. D'où l'étape de validation.
- **yt-dlp** est mis à jour à chaque démarrage du conteneur (redémarrez-le si une source casse).

## Développement

```sh
pip install -r requirements.txt pytest httpx
pytest tests
TVREGISTER_NO_WORKERS=1 DATA_DIR=./data uvicorn app.main:app --reload --port 8090
```
