# Gnosis — Audit et feuille de route du backend

Référence du code audité | `main` · `2971c6c` · 20 décembre 2026

Périmètre | Python 3.11, API FastAPI/WebSocket, agent, Ollama, outils, mémoire Chroma, ingestion, sauvegardes, CLI et validation automatisée. Usage local, un utilisateur, un processus. Interface exclue.

## Décision proposée

**Commencer par empêcher les modifications involontaires et les confirmations sans preuve.** La phase 4 reprend la mesure des performances envisagée précédemment et l’applique immédiatement à ces défauts. Mesurer dès la première livraison permettra de savoir si les protections augmentent les délais. Garder Qwen comme référence jusqu’à pouvoir attribuer les erreurs au bon composant.

| Ordre | Livraison | Effet attendu | Effort relatif |
|---|---|---|---|
| 4 | Intégrité des actions et mesures de départ | Une consigne ne modifie que la bonne cible. Une réponse interrompue est signalée. | L |
| 5 | Sessions et mémoire | Réinitialiser, corriger ou oublier a un effet prévisible entre deux conversations. | L |
| 6 | Disponibilité et rapidité | L’utilisateur sait si Gnosis attend, travaille, a échoué ou peut reprendre. | M à L |
| 7 | Qualité de l’assistant de code | Les tâches longues, les chemins complexes et le code généré deviennent vérifiables. | L |
| 8 | Connaissances et sauvegardes | Les sources restent à jour et les restaurations sont vérifiables. | M à L |
| 9 | Exploitation et maintenance | Les changements sont testables sur Windows et les erreurs sont diagnostiquables. | M |

M indique un chantier touchant plusieurs fonctions avec tests d’intégration. L implique plusieurs modules ou un changement du contrat de données. Le découpage et les seuils ci-dessous sont proposés, sans estimation calendaire. Chaque ligne de travail peut faire l’objet d’un changement relu séparément.

## Ce qui a été vérifié

- **Suite existante** — 214 tests réussis, 2 ignorés, 44,89 s. Les deux tests facultatifs de `test_embeddings.py` nécessitent `llama-index-core`. La CI exclut les deux clients manuels `test_ws.py` et `test_ws2.py`, comme cette exécution.
- **Environnement** — copie du commit sans le fichier local de configuration privée, fichiers fictifs et base Chroma isolée. TestClient exerce la route WebSocket dans le processus. Ollama 0.40.22 temporaire sur la boucle locale, Flash Attention désactivée. Le journal CUDA identifie la RTX 2070 Super, 37 couches sur 37 déportées. Qwen occupe 3 405 690 961 octets de VRAM sur autant déclarés. Le service temporaire a été arrêté.
- **Portée** — six messages sur une connexion, dont trois traités directement par le backend et trois avec génération Qwen. Pas de nouveau test de charge, de proxy réel, d’exécution Docker ou de restauration de la base personnelle. Cette exécution ne mesure pas un taux de fiabilité général.
- **Compléments** — réponses du modèle, stockage ou flux HTTP simulés selon le cas, et essai réel du gestionnaire d’approbation sur un fichier jetable. Les sondes complémentaires sont décrites ici et restent à intégrer à la suite. Les risques issus de la seule lecture du code sont signalés séparément.

### Six messages sur le backend réel

Le fichier `audit-input.txt` contenait `Ticket: PX-4139`. Les temps vont de l’envoi à la réponse terminale, après démarrage. Aucun appel de fonction du modèle sur les chemins directs. La mémoire utilise son propre modèle d’embeddings.

| # | Message | Composant et outil | Résultat et contrôle | Total |
|---|---|---|---|---|
| 1 | Lis audit-input.txt et retiens le ticket pour ma prochaine question. | Qwen, `read_file` réussi | Ticket PX-4139 correctement lu | 2,97 s |
| 2 | Quel était le numéro de ticket ? Réponds uniquement par le numéro. | Qwen, aucun outil | `PX-4139` exactement | 1,43 s |
| 3 | Enregistre AUDIT-783 dans synthese.txt | Backend direct | `Saved project memory: AUDIT-783 dans synthese.txt`. Fichier absent, fait partagé indésirable présent en base. | 0,11 s |
| 4 | Remember that project Zeta uses port 17097. | Backend direct | Fait ajouté et relu | 0,08 s |
| 5 | Correction: project Zeta uses port 8097, not 7097. | Backend direct | Le même ID passe de 17097 à 8097 malgré l’ancienne valeur inexacte. | 0,08 s |
| 6 | What port does project Zeta use? Number only. | Qwen, aucun outil | `8097`. Rappel fidèle à la base déjà modifiée à tort. | 0,54 s |

Ces deux mutations erronées se produisent avant toute génération. Changer de modèle ne corrigera donc pas ces exemples. Le tour 6 montre pourquoi il faut évaluer séparément l’écriture, la recherche et la réponse.

### Autres défauts reproduits

| Réf. | Comment reproduire sur une copie | Observation | Ancrage au commit audité |
|---|---|---|---|
| A | Demander de créer `absent.md`, simuler une réponse texte « J’ai créé absent.md. » sans appel d’outil. | `reason=done`, fichier absent. Le contrôle des octets intervient uniquement quand l’outil est exécuté. | `agent/core.py` 430–441 et 537–544, `agent/tools.py` 395–482 |
| B | Demander une fonction Python autonome. Simuler une réponse texte JSON décrivant une lecture de fichier fictif. | Liste proposée vide, mais `read_file` exécuté avec succès. Les protections propres à l’outil restent actives. | `agent/core.py` 97–113, 430–506, 1548–1590 |
| C | Préparer une écriture de v2 sur v1, modifier le fichier en v3 avant de valider, puis approuver. | v2 écrase v3 et le résultat indique `verified=True`. v3 subsiste en sauvegarde. | `agent/tools.py` 417–470, 942–997 |
| D | Simuler un flux HTTP 200 avec un fragment de texte, `done=false`, puis fin de flux. Répéter avec un paquet d’erreur seul. | Le fragment est déclaré terminé et sauvegardé. Le paquet d’erreur produit un succès vide. | `agent/core.py` 1155–1165, 1294–1321, 1372–1399 |
| E | Après une réponse, appeler `reset()` puis `learn_correction()` avec un stockage espion. | La correction reçoit la question et la réponse précédentes sous le nouvel ID de session. | `agent/core.py` 327–355, `server.py` 328–354 |
| F | Précharger une mesure modèle de 5 432 ms puis mémoriser directement un fait. | La mesure précédente est encore affichée. Les statistiques par type de tâche sont faussées. | `agent/core.py` 563–605, `server.py` 655–675 |
| G | Faire lever à un agent de test une `ValueError` avec un marqueur fictif interne. | Le marqueur revient tel quel dans `invalid_request`. Le test existant de masquage couvre `RuntimeError`. | `server.py` 512–529, `test_server.py` |

### Points solides à conserver

- Chemins confinés au projet, filtrage de certains répertoires, sauvegarde, remplacement atomique et relecture des octets. L’approbation est liée à une session, limitée dans le temps et consommée une fois.
- Identifiants de requête, limites de sortie, file bornée par connexion, tests de surcharge, d’interruption par réinitialisation et de reprise après délai.
- Faits de projet et échanges privés distincts, vérification après ajout et correction naturelle, conservation de l’ID et refus quand plusieurs candidats correspondent.
- Ingestion JSON reprenable, identifiants de fragments stables, validation d’une copie avant restauration et test de recherche après restauration.

### Comparaison avec les 133 scénarios historiques

Le bilan local antérieur à ces changements recensait 101 réussites sur 124 cas évaluables (81,5 %), 9 exclus faute de fait initial. Conversations à plusieurs tours 3/13, gestion d’erreur d’outil 9/13, tâches multifichiers 11/13. Médiane totale 3,46 s, p95 31,36 s. Les 4 éditions avaient réussi mais leur médiane atteignait 42,75 s.

Les outils proposés étaient déduits pour les 63 premiers cas et le contrôle du code a évolué. Le test présent ne permet pas de mesurer une amélioration en points. Les 133 scénarios constituent un réservoir de cas à rejouer. Les 867 restants n’ont pas été exécutés.

## Phase 4 — Fiabilité des effets et premiers indicateurs

**P0, à faire en premier.** Commencer chaque lot par un test reproduisant le défaut, puis appliquer le correctif et le rejouer. Le suivi minimal commence en 4.0, les mesures de charge viennent en phase 6.

| Lot | Travail et justification | Critère de passage |
|---|---|---|
| 4.0 | Créer une trace par requête dès sa réception. Réinitialiser les mesures même pour les réponses directes (F). Séparer chemins directs, Qwen et reprise. Corréler chaque outil au même identifiant. | Deux requêtes successives puis deux connexions concurrentes donnent des mesures indépendantes. Les faits directs ont zéro appel de génération. Aucune donnée privée dans les traces. |
| 4.1 | Distinguer action sur fichier et fait à mémoriser avant toute écriture. `agent/memory_intent.py` reconnaît « enregistre », « save » et « corrige » avant le traitement de fichier dans `run_task`. Représenter les demandes mixtes en étapes et clarifier les ambiguïtés. | Rejouer le tour 3, « Save output.md with exactly RESULT » et « Corrige le code qui est dans utils.py ». Aucune pollution mémoire. La création demande l’approbation prévue et produit le contenu exact après accord. Conserver les vraies consignes de mémoire privée et partagée. |
| 4.2 | Remplacer la recherche par sous-chaîne dans `correct_user_fact` (lignes 368–410) par la comparaison du sujet, de la propriété et de l’ancienne valeur entière. Si la propriété est incertaine, proposer une précision. | 7097 ne remplace jamais 17097. Tester aussi 1.0/11.0, deux propriétés de même valeur et deux corrections concurrentes. Si la cible est incertaine, conserver tous les ID, valeurs et dates. Adapter le test qui considère « 700 » comme correspondance partielle. |
| 4.3 | Valider chaque appel natif ou extrait de texte contre les outils autorisés pour ce tour et leur schéma, avant approbation ou exécution (B). Préserver les exemples JSON demandés comme texte. Séparer lecture locale, envoi externe et modification. | Aucun appel hors périmètre sur les tests simulés et les exemples de réponse en JSON. Un fichier contenant des consignes ne déclenche ni recherche externe ni écriture indue. |
| 4.4 | Conserver les actions attendues et les preuves obtenues dans un état de tâche structuré (A). Contrôler le texte final et `finish_task` avant diffusion. Pour une écriture, comparer le chemin, le contenu demandé quand il est exact et les invariants d’édition. | Aucun succès pour une action absente, refusée, échouée ou sur la mauvaise cible. Une checklist modifiée conserve les trois étapes et n’ajoute la quatrième qu’une fois. Si une étape sur deux échoue, indiquer laquelle a abouti. |
| 4.5 | Lier l’approbation à la version lue du fichier, y compris son absence initiale. Recontrôler sous verrou avant sauvegarde et remplacement (C). Faire réexaminer le nouveau diff en cas de conflit. | Les changements concurrents détectés restent intacts. Couvrir création concurrente, annulation et expiration. Tester les écritures depuis deux sessions et préciser les limites vis-à-vis des programmes externes. |
| 4.6 | Exiger un événement de fin valide pour une réponse textuelle et distinguer un appel d’outil complet d’un flux coupé (D). Après diffusion, empêcher une reprise qui répète le préfixe. Mapper les erreurs métier publiques et masquer les erreurs internes (G). | Fin prématurée, erreur Ollama, réponse vide, JSON cassé et coupure après premier texte donnent une issue explicite, sans sauvegarde comme réponse complète, sans double texte ni détail interne. La requête suivante fonctionne. |

## Phase 5 — Mémoire et continuité

**P0 pour 5.1**, à livrer avec les premières protections. **P1 pour le reste.**

1. **Réinitialisation complète.** Vider le dernier échange, les résultats en attente, l’état d’approbation et les références aux sources (E). Associer le retour utilisateur à un ID de tour valide. Après `reset`, la commande `correct` sans nouveau tour doit être refusée. Vérifier également l’interruption, la déconnexion et le changement de révision.
2. **Cycle de vie d’un fait.** Centraliser ajout, correction, édition par ID et oubli sous la même politique de concurrence et de vérification. Actuellement `edit_user_fact` ne relit pas son écriture et `forget_user_fact` effectue plusieurs suppressions séparées. Prévoir un ID d’opération pour les reprises après résultat inconnu. Tester panne après écriture, double envoi, suppression partielle et redémarrage. Une répétition ne doit jamais dupliquer le fait.
3. **Provenance et oubli.** Les échanges mémorisés après rappel et les résumés n’ont pas systématiquement de lien avec le fait d’origine. Conserver les ID et versions sources. Écarter les copies périmées, même après correction dans une autre connexion. Aligner la commande CLI `/forget` sur la suppression par ID et portée. Tester A et B ouvertes, puis redémarrage. L’ancien fait ne doit plus revenir comme actuel et les données indépendantes restent accessibles.
4. **Préserver le fil de discussion.** Une révision globale peut aujourd’hui remplacer l’ID d’une autre session et vider tout son historique (`run_task`). Invalider les éléments dépendants du fait modifié. Vérifier qu’une correction du port dans A conserve le ticket privé de B sans révéler celui de A. Distinguer une nouvelle connexion d’une reprise volontaire.
5. **Mémoire utile et maîtrisée.** Le retour positif CLI peut transformer un échange en connaissance partagée et le dernier ID d’échange est global à l’objet mémoire. Séparer évaluation et publication explicite. Définir conservation et purge des échanges privés devenus inaccessibles. Mesurer rappel, absence de réponse justifiée et confusion entre sujets proches sur un jeu bilingue.

## Phase 6 — Délais, charge et disponibilité

**P1.** Les points suivants proviennent de la lecture du code, sauf les mesures de démarrage et le cas F.

- **Mesurer où passe le temps.** Horodater réception, file de connexion, file GPU, récupération, premier fragment Ollama, premier texte réellement envoyé, chaque outil, écriture et fin. Ajouter nombre de tentatives, modèle, taille du contexte et motif de fin. Distinguer attente de validation humaine et calcul. Ne pas additionner des durées imbriquées. Un événement absent reste « non mesuré ».
- **Rendre la file équitable.** Dans `server.py` le sémaphore englobe tout le tour, y compris les outils et réponses directes. Les messages en attente sur une même connexion peuvent attendre avant le début du chronomètre. Borner l’attente totale dès réception, réserver le GPU aux opérations qui le nécessitent et mesurer la concurrence avec les embeddings. Tester 1, 2 puis 4 connexions, commande courte derrière un long travail et client lent. Ne pas augmenter le parallélisme GPU sans mesure.
- **Limiter les attentes.** Coordonner le plafond serveur de 120 s, les outils de lecture limités à 15 s, les tentatives HTTP et les travaux en thread. Un thread peut continuer après annulation. Couvrir arrêt pendant outil, reprise après approbation, fin de flux et annulation de requêtes déjà en file. Chaque ID accepté doit recevoir une issue identifiable tant que la connexion existe.
- **Démarrage et état réel.** La détection GPU locale a pris environ 59 s avant les tests. Les préchauffages absorbent les exceptions et `/ready` vérifie la présence de certains modèles sans tester la génération. Distinguer démarrage, prêt, dégradé et indisponible. Vérifier aussi `MODEL_FAST` s’il diffère et conserver le dernier contrôle fonctionnel daté, sans générer à chaque sonde. Simuler modèle absent, service bloqué et reprise.
- **Réduire le travail inutile.** `_should_use_rag` lance les recherches pour presque chaque demande. Mesurer séparément le coût des recherches de connaissances, corrections et échanges. Tester le contournement pour le code autonome et le calcul simple, avec une vérification des rappels implicites. Un défaut de mémoire ne doit pas devenir une affirmation d’absence de souvenir.

## Phase 7 — Qualité du travail de Gnosis sur le code

**P1 pour les tâches multifichiers, P2 pour l’extension des capacités.** Dépend des preuves d’action de la phase 4.

| Travail | Point de départ | Validation |
|---|---|---|
| Comprendre le projet | `_file_action_steps` produit du texte qui est ensuite redécoupé pour retrouver les chemins. « Lis mes notes.txt » ne conserve que `notes.txt` dans la sonde. Utiliser des cibles structurées et des chemins relatifs réutilisables. | Tester espaces, accents, sous-dossiers, chemins Windows, noms identiques et formats non listés. Si deux cibles restent plausibles, obtenir une précision sans mutation. |
| Lire et modifier les grands fichiers | `read_file` refuse au-delà de 16 Kio. Ajouter lecture par plages, recherche locale avec limites, diff ciblé et contrôle de version. Garder les limites de volume et le confinement actuels. | Modifier une fonction de 20 lignes dans un fichier de 100 Kio, puis vérifier que les autres octets, les fins de ligne et l’encodage sont conservés. |
| Gérer plusieurs actions | La boucle ne garde que le premier appel. Les échecs mémorisés sont effacés par toute lecture réussie. Suivre dépendances et progression, détecter aussi les cycles A-B-A sans progrès. | Lire deux sources, comparer, produire un résultat, vérifier le contenu. Une source absente empêche la sortie dépendante. Une lecture indépendante reste possible. |
| Préserver le contexte | Le calcul mémoire compte tous les schémas avant sélection et tout l’historique avant réduction. Seule la copie envoyée est réduite. Budgéter après routage, réduire l’historique en RAM par tours complets, conserver demande, résultats utiles et corrections. | Sur 30 tours, retrouver une contrainte ancienne et une valeur corrigée, sans appel orphelin ni croissance continue du contexte conservé. |
| Évaluer le code | Distinguer analyse statique, exécution et correction fonctionnelle. Le test historique de forme ne prouve pas qu’une fonction calcule juste. | Rejouer « fait moi une fonction python pour calculer pi ». Vérifier syntaxe et signature. Vérifier la précision uniquement dans un environnement isolé disponible. Sans celui-ci, marquer l’exécution non évaluée. |
| Justifier les réponses | Conserver source, passage et statut. `search_web` peut renvoyer un succès sans réponse ni source exploitable. | Une question locale utilise le fichier disponible. Une recherche infructueuse est identifiée. Aucun paquet, numéro ou résultat de test inventé dans le lot de référence. |

## Phase 8 — Ingestion et récupération des données

**P2**, à avancer avant un nouvel import massif. Les risques de cette section sont déduits du code. Aucun import de données personnelles n’a été réalisé.

1. **Versions documentaires.** Les ID dérivent du chemin et de la position. La réimportation d’un document raccourci peut laisser ses anciens fragments. Préparer une nouvelle version, la publier après contrôle et retirer les positions obsolètes. Tester un document de dix fragments réduit à trois, déplacé puis supprimé. Après interruption, une seule version complète doit rester consultable.
2. **Exactitude des données proches.** `ingest.py:_ingest_chunks` peut rafraîchir la date d’un voisin au lieu de stocker un changement. Distinguer identité exacte et similarité. Isoler documents, faits et résumés lors de la comparaison. Tester deux fichiers presque identiques avec ports différents et des sources distinctes. Conserver la provenance des deux.
3. **Modèle d’embeddings.** Conserver le nom du modèle, la dimension, la métrique, la version du découpage et la source. Évaluer les seuils sur des exemples FR/EN. Tester toute réindexation sur une copie avec retour arrière avant de changer la base active.
4. **Restauration.** Compléter les tests existants de manifeste et de restauration par un exercice avec les trois collections, un fait corrigé, un fait oublié et une recherche privée. Mesurer durée et espace nécessaires, tester index endommagé et fichiers verrouillés sous Windows. En cas d’échec, la base active doit être utilisable.

## Phase 9 — Maintenabilité et exploitation

**P2**, avec les contrôles d’accès à avancer avant toute ouverture réseau.

- **Rendre les responsabilités lisibles.** Extraire progressivement le client Ollama et son décodeur, la politique d’outils, le suivi des tâches et le stockage. Séparer transport WebSocket et exécution. Supprimer les branches redondantes de mémoire de projet dans `run_task` après couverture. Conserver les mêmes événements publics pendant la réorganisation.
- **Unifier la configuration.** Le client est Ollama même si la configuration accepte d’autres fournisseurs. Valider le fournisseur réellement disponible, les modèles, les options GPU, le profil et les budgets dès le lancement. Indiquer les capacités désactivées. Tester les configurations invalides et le démarrage hors ligne.
- **Protection des données.** Conserver le mode local par défaut. Pour un déploiement réseau, définir des origines exactes, exiger une authentification adaptée et éviter les secrets dans les URL. Désactiver les impressions de code et de diff en mode automatique dans les journaux ordinaires. Vérifier par marqueurs fictifs les logs et erreurs publiques. Le modèle actuel suppose un seul utilisateur.
- **Tests continus.** Ajouter une exécution Windows aux tests Linux. Séparer tests rapides, Chroma, options facultatives et intégration Ollama sur machine équipée. Publier les cas ignorés et leur raison. Renforcer `scripts/backend_integration.py` qui accepte actuellement toute réponse contenant « 5 » et affiche la VRAM sans exiger de seuil.

## Protocole pour décider de passer à la suite

### 1. Tests ciblés à chaque correction

Reproduire d’abord le cas dans une base et un répertoire jetables. Tester la réussite, le refus ou l’erreur, puis la requête suivante. Pour une mutation, comparer l’état avant et après indépendamment du texte de Qwen. Pour le stockage, vérifier ID, valeur, portée et nombre de lignes. Pour un fichier, vérifier chemin, contenu exact ou diff attendu et fichiers voisins. Un défaut d’intégrité reproductible bloque le passage au lot suivant.

### 2. Lot pilote proposé de 50 scénarios

| Famille | Nombre | Contrôle indépendant |
|---|---:|---|
| Questions simples et code | 8 | Réponse de référence, syntaxe, absence d’appel inutile |
| Lectures, modifications et conflits | 10 | Outil, cible, diff, sauvegarde et refus |
| Demandes mixtes ou ambiguës | 6 | Aucune mutation avant clarification si nécessaire |
| Plusieurs fichiers et plusieurs tours | 8 | Deux sources, rappel exact et étapes conservées |
| Mémoire, correction, oubli et reset | 10 | État Chroma, isolement, vérification après réouverture |
| Erreurs, interruption et charge | 8 | Quatre cas de panne et deux paires réellement simultanées |
| **Total** | **50** | Les tours préparatoires et les approbations sont comptés séparément. |

Exécuter le même jeu sur le commit de référence et le candidat avec les mêmes paramètres et fixtures, dans des bases neuves. Distinguer démarrage à froid et requêtes après préchauffage. Versionner le jeu de tests et garder une partie des formulations inédites pour la validation finale. Adapter `scripts/phase3_benchmark.py` qui alterne actuellement entre deux connexions et vérifie une sous-chaîne. Synchroniser les départs pour mesurer une charge simultanée. Écrire chaque résultat dès sa fin dans un rapport persistant hors du dossier jetable.

### 3. Seuils de décision proposés

| Indicateur | Condition pour avancer |
|---|---|
| Intégrité | Zéro mutation injustifiée, fuite entre sessions, perte de modification concurrente constatée ou confirmation sans preuve. Tout incident déclenche une analyse individuelle. |
| Qualité | Au moins 45/50 scénarios valides réussis, avec détail par famille. Corriger et rejouer les cas invalides du protocole. Un petit échantillon ne suffit pas pour garantir un taux en production. |
| Délais | Mesurer premier texte visible et fin en médiane et p95. Objectif initial à chaud, premier texte médian ≤ 2 s sur demandes simples et p95 de bout en bout ≤ 30 s sur requêtes ordinaires hors attente humaine. Établir des références séparées pour tâches multiples et charge. |
| Continuité | Aucun blocage sans issue. Tester un plafond indépendant du serveur dans le client, arrêter le lot après deux dépassements consécutifs, conserver le rapport partiel et vérifier la reprise. |
| Comparabilité | Classer chaque échec par cause principale, modèle, choix d’outil, exécution de l’outil, backend ou protocole. Garder « indéterminé » si la trace ne tranche pas. Avec moins de 20 mesures dans une famille, examiner les temps individuels. |

Après réussite du pilote, passer à des lots de 100 à 200 seulement si on cherche à mesurer la stabilité. Ne pas extrapoler les taux à 1 000 scénarios. Publier les nombres lancés, terminés, évaluables, réussis, exclus et interrompus, ainsi que l’identifiant du commit, les paramètres et la résidence GPU.

## Première livraison conseillée

Ouvrir avec les tests des tours 3 et 5, le cas E et la mesure F. Corriger ensuite le routage fichier/mémoire, la comparaison exacte et la réinitialisation. Rejouer les six messages sur une base neuve. Le tour 3 doit désormais conduire à une demande d’approbation, puis créer uniquement `synthese.txt` après validation. Le tour 5 doit laisser le port intact et le tour 6 doit répondre **17097**. Cette séquence fournit un premier résultat vérifiable avant de modifier la boucle d’outils.
