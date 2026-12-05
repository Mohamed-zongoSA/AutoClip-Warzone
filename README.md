# AutoClip Warzone

Programme Windows qui transforme automatiquement un enregistrement de partie Call of Duty Warzone en deux vidéos prêtes à publier, sans montage manuel.

## Ce qu'il fait

1. **Il repère tes parties.** Le programme lit l'interface du jeu et retrouve le début et la fin de chaque partie dans l'enregistrement, en ignorant les menus et les temps d'attente.
2. **Il repère tes kills.** Il surveille le compteur d'éliminations, en haut à droite de l'écran, quatre fois par seconde, et date chaque kill au quart de seconde près.
3. **Il fabrique une compilation TikTok.** Pour chaque kill, il garde quelques secondes avant et après (de 2 à 60 s, au choix), recadre l'image en vertical 9:16 (1080x1920), et enchaîne les clips avec des fondus.
4. **Il fabrique une version large.** Toutes les parties à la suite, en 1080p, sans les menus entre elles.
5. **Il améliore l'image des clips TikTok (option).** Le recadrage vertical ne garde qu'une bande de 608x1080 pixels : au lieu de l'étirer, le programme peut l'agrandir avec une IA (Real-ESRGAN, via Video2X) sur la carte graphique.
6. **Il ajoute le logo BlacKICE** sur les deux vidéos, à des endroits où il ne cache rien de l'interface du jeu.
7. **Il produit un rapport** avec les parties, les kills et les clips, et leurs horaires.

Le son est normalisé pour les réseaux sociaux, et l'encodage passe par la carte NVIDIA (NVENC) quand elle est présente.

## Configuration requise

1. Windows 10 ou 11.
2. Un enregistrement de Warzone en 16:9, avec l'interface du jeu en français.
3. Une carte NVIDIA, conseillée pour la vitesse et nécessaire en pratique pour l'upscaling IA. Sans elle, le rendu passe par le processeur.

## Installation (une seule fois)

Double clic sur `installer.bat`. Il fait tout dans l'ordre, et peut être relancé sans risque :

1. Installe Python 3.12 avec winget s'il est absent.
2. Installe ffmpeg avec winget s'il est absent.
3. Crée l'environnement Python `.venv` et installe les dépendances de `requirements.txt` (numpy et opencv).
4. Télécharge Video2X 6.4.0 dans `tools\video2x`, pour l'upscaling IA des clips TikTok, et vérifie les bibliothèques Visual C++.
5. Liste les cartes graphiques vues par Video2X, repère la carte NVIDIA et enregistre son numéro et le chemin de Video2X dans `config.json`.

Si Python ou ffmpeg viennent d'être installés et que le script dit qu'ils ne sont pas encore visibles, ferme la fenêtre et relance `installer.bat`.

## Utilisation

1. Double clic sur `lancer.bat`.
2. Le programme affiche les vidéos de ton dossier. Tape le numéro de la nouvelle vidéo, son nom, ou colle son chemin complet.
3. Indique l'intervalle en secondes, entre 2 et 60 : c'est le temps gardé avant et après chaque kill. Appuie sur Entrée pour garder la dernière valeur utilisée.
4. Choisis ce que tu veux produire : 1 pour TikTok, 2 pour le format large, 3 pour les deux.
5. Si tu produis la compilation TikTok, réponds O ou N à la question sur l'upscaling IA. Entrée garde le dernier choix.
6. L'analyse démarre. Le programme affiche ensuite les parties détectées, la liste des kills et des clips, et enregistre ce rapport dans `rapport.txt`.
7. Réponds O pour lancer le rendu, ou N pour t'arrêter là. Si tu relances le programme sur la même vidéo, l'analyse déjà faite est réutilisée : changer l'intervalle ne prend que quelques secondes.

Les fichiers produits sont rangés dans un dossier `<nom de la vidéo>_rendus` à côté de la vidéo :

1. `<nom>_TikTok.mp4` : la compilation verticale 1080x1920, avec un fondu de 0,5 s entre les clips.
2. `<nom>_large_1080p.mp4` : toutes les parties à la suite, avec un fondu de 1 s entre elles.
3. `rapport.txt` : les parties, les kills et les clips, avec leurs horaires.
4. `analyse.npz` : la mémoire de l'analyse, réutilisée au prochain lancement.

## Affichage pendant le rendu

Avant de lancer le rendu, le programme affiche le temps estimé (par exemple « Temps de rendu estimé : ~2:36:10 (dont upscaling IA ~2:27:37, à 4,2 i/s) »). Pendant le rendu, l'écran se lit de bas en haut :

1. La dernière ligne est la barre de progression globale de tout le travail, avec le temps écoulé, le temps restant et le temps total estimés :
   `#================$------------------------# (54%)  écoulé 1:12:05  reste ~1:01:30  total ~2:13:35`
2. Juste au-dessus, la ligne « En cours » indique l'étape actuelle et son avancement (pour l'IA : images traitées et vitesse).
3. Au-dessus, une ligne par clip terminé : `[OK]` avec ou sans IA et le temps passé, ou `[!!]` en cas d'échec de l'IA, avec la raison et les lignes d'erreur de Video2X. Le clip est alors refait sans IA.
4. À la fin : le nombre de clips passés par l'IA et le temps total.

La sortie technique de ffmpeg et de Video2X n'est pas affichée, sauf en cas d'erreur. La vitesse de l'IA mesurée pendant le rendu est enregistrée dans `config.json` (`upscale_vitesse`) pour rendre l'estimation suivante plus juste.

## Reprise d'un rendu interrompu

Si un rendu s'arrête (Ctrl+C, plantage, coupure de courant), relance simplement `lancer.bat` et choisis la même vidéo. Le programme propose de reprendre avec les mêmes réglages :

1. L'analyse de la vidéo n'est pas refaite.
2. Les clips TikTok déjà terminés sont gardés (vérifiés un par un : format 1080x1920 et durée complète). Seuls les clips manquants sont faits.
3. Si la compilation TikTok était finie, elle est gardée et seule la version large est faite.

Le suivi est enregistré dans le dossier des rendus : `reprise.json` (réglages du rendu, supprimé quand tout est fini) et `_clips_temp/plan.json` (clips terminés). Si tu choisis d'autres réglages (intervalle ou IA), les anciens clips sont supprimés et refaits.

## Protections pendant le rendu

1. **Video2X figé** : s'il n'avance plus pendant 3 minutes, il est arrêté et relancé une fois. S'il bloque encore, le clip est fait sans IA et signalé `[!!]`.
2. **Mise en veille** : Windows ne se met pas en veille pendant le rendu (l'écran peut s'éteindre).
3. **Clic dans la console** : la sélection de texte est désactivée pendant le rendu. Avant, un clic dans la fenêtre mettait le programme en pause jusqu'à Échap.
4. **Journal** : toutes les lignes `[OK]` et `[!!]` sont aussi écrites dans `journal_rendu.txt`, dans le dossier des rendus.

## Upscaling IA des clips TikTok

Il s'applique uniquement à la compilation TikTok, et uniquement aux clips déjà découpés. La vidéo brute et la version large ne passent jamais par l'IA.

Pour chaque clip :

1. Le kill est découpé dans la vidéo brute et recadré en 9:16 à sa taille native, soit 608x1080 pour un enregistrement 1080p, sans agrandissement.
2. Video2X agrandit ce clip avec Real-ESRGAN sur la carte graphique.
3. Le clip est ramené en 1080x1920, les couleurs sont appliquées et le son est repris dans la vidéo brute.
4. L'assemblage avec les fondus est ensuite le même que sans IA.

Sans IA, l'image 608x1080 est simplement étirée (lanczos et accentuation), ce qui la rend plus floue.

Réglages dans `config.json` :

1. `upscale_ia` : dernier choix fait au lancement (true ou false).
2. `upscale_modele` : modèle Real-ESRGAN. Par défaut `realesr-animevideov3`, le plus rapide et le seul qui accepte le facteur 2 (il accepte aussi 3 et 4). Les deux autres modèles fournis avec Video2X 6.4.0, `realesrgan-plus` et `realesrgan-plus-anime`, ne fonctionnent qu'avec `upscale_facteur` à 4, et sont beaucoup plus lents.
3. `upscale_facteur` : facteur d'agrandissement, 2 par défaut.
4. `video2x_chemin` : chemin de `video2x.exe` s'il n'est pas trouvé tout seul.
5. `video2x_gpu` : numéro de la carte à utiliser. Laisse `null` pour le choix par défaut. Si Video2X tourne sur la puce graphique du processeur au lieu de la RTX, lance `video2x --list-gpus` (ou `video2x -l`) et mets le numéro de la RTX.

Si Video2X est absent, la compilation est faite sans IA. Si Video2X échoue sur un clip, ce clip est refait sans IA et le programme l'indique à la fin.

L'upscaling est lent : plusieurs minutes de calcul par minute de clip sur une RTX 3050 portable. Teste d'abord avec un intervalle court.

## Logo BlacKICE

Le logo `autoclip/assets/logo_blackice.png` (PNG transparent) est ajouté automatiquement sur les deux vidéos, pendant l'assemblage final :

1. Compilation TikTok : en haut au centre, sous la boussole et le nom du lieu, 340 pixels de large. Cette zone ne contient aucun élément du HUD.
2. Version large : en haut à droite, sous les compteurs d'escouades, de joueurs et de kills, 270 pixels de large.

Réglages dans `config.json` :

1. `logo` : true pour ajouter le logo, false pour le retirer.
2. `logo_fichier` : chemin d'un autre PNG. Laisse vide pour utiliser le logo BlacKICE fourni.

La position et la taille se règlent au début de `autoclip/render.py`, dans `LOGO_TIKTOK` et `LOGO_LARGE`.

## Comment les kills sont détectés

Le programme lit le coin supérieur droit de l'écran, 4 fois par seconde. Une élimination est retenue quand le compteur sous la tête de mort augmente. Le flash bleu de l'icône sert à dater le kill au quart de seconde près. Les fonds bleus (ciel, menus) sont écartés, ainsi que le compteur d'un coéquipier quand tu es spectateur, et les kills faits pendant l'échauffement avant une partie. Les kills rapprochés sont regroupés dans un même clip.

Les parties sont repérées grâce à l'icône des équipes en vie. Une coupure de moins de 45 s (mort, killcam, réapparition) reste dans la même partie. Le programme ajoute 3 s avant et 8 s après chaque partie pour garder l'écran de classement.

## Limites à connaître

1. Le programme est réglé pour l'interface actuelle de Warzone en français, enregistrée en 16:9. Une mise à jour du jeu qui déplace ou redessine le compteur peut le rendre aveugle : dans ce cas, le rapport affichera zéro kill.
2. Un kill crédité après ta mort, alors que tu regardes un coéquipier, est compté. Le clip correspondant montre alors la vue du coéquipier.
3. La phase d'échauffement avant une partie peut rester dans la version large, car l'interface du jeu y est déjà affichée.
4. Le rendu utilise ta carte NVIDIA (NVENC). Sans carte NVIDIA, il passe automatiquement par le processeur, ce qui est plus lent.

Vérifié sur la session du 3 décembre 2026 : 4 parties détectées, et 28 kills retrouvés (les 27 contrôlés à la main, plus le kill de la partie 3 crédité après ta mort).

## Licence

MIT. Voir le fichier `LICENSE`.
