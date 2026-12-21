# Gnosis — Audit du backend après les phases 1 à 9

**Référence auditée** · [main, 62010a5](https://github.com/EdgarWantsToLearn/my_ai/tree/62010a5342bacddf727e8149112fec0985a2812c) · Windows · Python 3.11 · Ollama · RTX 2070 Super

## Décision proposée

Maintenir Gnosis en usage local, avec confirmation des écritures. Traiter en premier les opérations dont le résultat réel contredit la réponse du backend. Reporter l’import massif et l’ouverture réseau jusqu’aux validations correspondantes. Conserver Qwen comme référence pendant ces travaux pour isoler l’effet des changements de code.

Les phases précédentes ont apporté un socle utile. Le choix du fichier, la mémoire partagée et le rejet d’une correction incorrecte fonctionnent sur le scénario historique. Les prochains gains viennent principalement de la façon dont Gnosis prouve ses actions, conserve ses données et se remet d’un incident.

## Périmètre et méthode

Revue du serveur FastAPI, de la CLI, du client Ollama, du choix et de l’exécution des outils, de la mémoire, de Chroma, des imports, des sauvegardes, de la configuration, des scripts de mesure et de la CI. Aucun changement de code applicatif. Fichiers et collections de test temporaires. Requêtes WebSocket via FastAPI TestClient avec Ollama réel, sans mesurer le transit sur un réseau distant. Les annulations, erreurs de stockage et absences d’appel sont également vérifiées par injection de pannes ou substitution de réponse, identifiées ci-dessous.

- **Exécution locale de cet audit** — 278 tests réussis, un échec, aucun ignoré en 71,72 s avec les dépendances facultatives. Trois reprises ciblées de la restauration réussies. Elles ne remplacent pas le résultat initial.
- **Référence antérieure** — [CI 62010a5](https://github.com/EdgarWantsToLearn/my_ai/actions/runs/50697398696), 244 tests backend par système. Les 35 tests nécessitant Ollama passent sur machine équipée dans un groupe distinct. Une CI verte ne couvre donc pas la restauration avec le modèle réel.
- **Modèles observés** — qwen3:4b-instruct, 3 405 690 961 octets en VRAM sur autant déclarés par Ollama, et nomic-embed-text. Docker indisponible. Exécution de code en conteneur, réseau public, charge soutenue et coupure électrique non validés. Aucun test de 1 000 requêtes. Les temps individuels ci-dessous ne constituent pas une distribution de production.

## Ce qui a progressé

Rejeu des six messages de [l’audit précédent](BACKEND_AUDIT_ROADMAP.md), dans la même conversation. La validation du troisième tour est une réponse supplémentaire.

| Tour | Contrôle indépendant | Résultat observé | Durée |
|---|---|---|---:|
| 1 | Ticket du fichier audit-input.txt | read_file, PX-4139, source inchangée | 2,67 s |
| 2 | Rappel sans nouvel outil | PX-4139 exactement | 0,64 s |
| 3 | Enregistrer AUDIT-783 dans synthese.txt | Approbation, write_file, read_file, octets exacts et aucun fait partagé | 3,53 s |
| 4 | Mémoriser le port Zeta | Une ligne de projet contenant 17097 | 0,12 s |
| 5 | Remplacer 7097 par 8097 alors que la vraie valeur est 17097 | Refus explicite, même ID et même valeur | 0,01 s |
| 6 | Relire le port | 17097 exactement | 0,82 s |

Autres observations avec Qwen. La demande historique de calcul de π a reçu une fonction de Leibniz en 5,58 s, sans exécution du code. La création de checklist a produit trois lignes dans l’ordre du guide, avec confirmation et relecture. Une lecture de deux fichiers a retourné 7711 et 9876 après deux appels. Après un fichier absent, Gnosis a expliqué l’absence puis répondu 23 à 11 + 12. Conserver ces exemples comme tests de non-régression.

## Défauts constatés et preuves

### A · La recherche peut devenir indisponible après une restauration — P0

Dans [test_phase8_4.py](../tests/test_phase8_4.py), la validation de la copie et le remplacement ont réussi. La recherche de corrections de Vega a ensuite échoué lors de la requête filtrée sur knowledge, [memory.py, ligne 533](../agent/memory.py#L533). Chroma signale « Error creating hnsw segment reader: Nothing found on disk ». La même erreur est apparue dans un autre essai après un échec simulé de publication. La cause commune reste à établir.

Sur une copie fraîche du premier échec, le comptage a retrouvé 1 conversation, 2 entrées de connaissances et 1 correction. La recherche applicative a reproduit la panne. Dans une autre série de processus, les copies avant restauration, sauvegardée et restaurée ont toutes renvoyé Orion 9402 et Nacre 9347 avec des requêtes directes. Trois tests complets isolés ont ensuite réussi. Les données restent lisibles dans ces essais. Aucune preuve de corruption définitive.

[backup.py](../backup.py#L177) vérifie une requête sur un vecteur par collection avant la bascule. Ce contrôle ne rejoue ni le parcours de correction, ni les filtres privés après réouverture au chemin final. Le script de sauvegarde sans base affiche une erreur puis retourne normalement. Une automatisation peut croire qu’une sauvegarde a été créée.

### B · Une écriture survit au délai annoncé — P0

Essai WebSocket avec un délai de 0,5 s et un retard artificiel de 1,7 s avant le véritable ajout de fait. Au message « Request timed out », zéro fait. Après fin du travail en arrière-plan, le port Maple 8391 est présent. La requête suivante a reçu 11. Le délai normal est de 120 s. Le test prouve le mécanisme, pas sa fréquence.

[server.py](../server.py#L599) annule la tâche asynchrone et réinitialise l’agent. [storage.py](../agent/storage.py) délègue le stockage à un thread qui peut continuer. Les écritures de fichiers approuvées disposent déjà d’un contrôle avant remplacement. Étendre cette discipline aux autres mutations en tenant compte des opérations déjà engagées. Une perte de connexion après validation durable doit permettre de retrouver le résultat.

### C · Une publication ratée peut effacer un échange — P0

Deux bases neuves. Publier Orion 4301, stocker une conversation avec les références de cette version, préparer Orion 4302 et simuler une erreur dans _commit. Dans les deux essais, le manifeste actif est resté sur 4301, mais le nombre d’échanges associés est passé de 1 à 0. [documents.py](../agent/documents.py#L135) retire les références avant de remplacer le manifeste. La suppression suit le même ordre. Un simple déplacement du nettoyage après publication créerait une fenêtre de lecture périmée. Il faut aussi filtrer les références retirées à la lecture et reprendre le nettoyage après incident.

### D · Deux identités pour une source documentaire — P1, bloquant avant import massif

Avec LlamaIndex activé, importer le dossier relatif docs contenant note.txt avec le port 1111. Modifier le fichier et importer directement le port 2222. Deux sources et deux contenus sont restés indexés. Le chemin du premier import contenait docs/docs/note.txt. Un fichier ensuite vidé et réimporté par dossier n’a retiré aucune des valeurs. Le test Windows a aussi montré des formes courtes et longues du chemin temporaire.

[ingest.py](../ingest.py#L613) saute les textes vides et ajoute à nouveau le dossier à un chemin relatif qui le contient déjà. Les imports directs et les commandes de suppression utilisent abspath. Le parcours de dossier accumule les textes et les fragments en mémoire et ne fournit pas le même contrôle de modification de source que le parcours fichier. [documents.py](../agent/documents.py#L113) peut recalculer les embeddings avant de constater que la signature finale est inchangée. Aucun débit à grande échelle n’a été mesuré.

### E · Un format de réponse peut faire disparaître l’action demandée — P1

Essai réel dans une nouvelle conversation. a.txt contenait 7711. « Lis a.txt et donne un exemple JSON avec sa valeur. » a produit du pseudo-code et la valeur fictive content_from_a.txt, sans read_file, avec un événement done. Le même fichier a été lu correctement dans une demande de comparaison. [tool_policy.py](../agent/tool_policy.py#L95) masque tous les outils pour la combinaison exemple puis JSON, même avec une source explicite.

En substituant une réponse texte sans outil, le backend a aussi accepté done avec 0/1 puis 0/2 lectures effectuées. Une création de fichier sans appel a bien été signalée comme non confirmée. [_unfinished](../agent/core.py#L374) vérifie les écritures. Les lectures demandées sont surtout contrôlées avant une écriture. Distinguer une tentative infructueuse honnêtement rapportée, une lecture partielle et une réponse qui n’a aucune preuve.

### F · Les commandes de gestion ne bénéficient pas toutes du même traitement — P1

Une erreur de stockage simulée sur la commande memories a donné un événement fatal et la requête suivante est restée en attente dans le client de test. L’essai a été arrêté manuellement. [server.py](../server.py#L381) exécute ces commandes en dehors du circuit normal de chronométrage et de gestion des erreurs. Le test ne permet pas de conclure à un blocage identique avec tous les clients réseau. Le texte privé de l’exception n’est pas apparu dans la réponse observée.

## Risques à confirmer par des tests

| Domaine | Constat de lecture | Mesure proposée |
|---|---|---|
| Modèle et contexte | [core.py](../agent/core.py#L167) estime le budget, [ollama_client.py](../agent/ollama_client.py#L459) mesure le prompt. Un schéma d’outils complet et un historique long peuvent laisser peu de place aux sources. | Comparer les tokens estimés, réels et les faits retenus à 1, 10 et 30 tours. |
| Mémoire et corrections | Les références viennent notamment des documents retrouvés pendant le tour. Une reformulation issue du seul historique ou après approbation peut perdre son origine. Les corrections sont dédupliquées après une recherche limitée. | Tester un fait repris indirectement, corrigé puis oublié, deux conversations, un redémarrage et plus de 20 corrections voisines. |
| Outils et fichiers | [core.py](../agent/core.py#L433) vérifie la présence de lignes lors d’un ajout. Ce contrôle seul ne garantit ni l’ordre ni les répétitions. [tools.py](../agent/tools.py#L466) remplace la sauvegarde avant la dernière validation de l’écriture. | Vérifier les octets, les doublons, les fins de ligne et l’ancienne sauvegarde après annulation, conflit ou erreur disque. |
| Charge et délais | Les limites WebSocket sont par connexion. Le sémaphore de génération ne régule pas toutes les recherches ou écritures déléguées. Les clients de [mesure](../scripts/phase3_benchmark.py#L36) attendent les événements sans limite indépendante par message. | Mesurer la saturation et la reprise avec 1, 2 puis 4 connexions. Dissocier attente GPU, stockage, génération et validation humaine. |
| Maintenance | [clear_memory.py](../clear_memory.py) lit tous les ID puis supprime en une fois. Le stockage privé n’a pas de rétention automatique. Les sauvegardes peuvent restaurer des faits oubliés. | Mesurer sur copie le coût d’une purge, prévoir aperçu, lots bornés, contrôle des comptes et politique explicite de restauration. |
| Configuration et déploiement | Le backend reste mono-utilisateur. Le proxy fourni, la liaison locale et le mode réseau strict sont des configurations distinctes. Docker est absent. | Maintenir le mode local. Tester séparément le proxy réel, les origines, la transmission des identifiants par en-tête, les erreurs, les logs et l’arrêt des conteneurs avant activation. |
| Exploitation et tests | Le benchmark valide une sous-chaîne et parcourt deux connexions en alternance. Un résultat contenant à la fois un bon et un mauvais code peut passer. Le temps du premier texte manque. | Vérifier le format demandé, la source, le statut terminal et les fichiers. Tester la simultanéité avec une barrière et enregistrer les résultats partiels. |

## Nouvelle roadmap proposée

Les numéros continuent la première feuille de route. Les volumes et délais ci-dessous sont des critères de validation proposés. Ils n’ont pas encore été atteints dans cet audit. Avant chaque correctif, figer le cas qui échoue. Rejouer ensuite le cas, son refus et le tour suivant. Ne pas franchir un seuil en ignorant un test instable.

### Phase 10 — Rendre la restauration fiable · P0

1. **10.1 Reproduction.** Conserver une base synthétique en échec, ses versions de dépendances, le profil d’embeddings et l’ordre des appels. Comparer petit et grand index, lecture filtrée ou non, même processus et processus neuf. Utiliser uniquement des copies.
2. **10.2 Diagnostic.** Séparer erreur d’index, erreur d’embeddings, données absentes et résultat vide. Examiner la séquence réelle conversations → corrections → knowledge et le chargement à froid. Établir la cause avant de changer de version Chroma ou de reconstruire un index.
3. **10.3 Bascule.** Ajouter un contrôle métier sur la copie puis au chemin final, en libérant les handles Windows. En cas d’échec, revenir à l’ancienne base, vérifier son ouverture, conserver la copie en échec et retourner un code non nul. Aucune reconstruction destructive automatique.
4. **10.4 Exploitation.** Rendre les codes de sortie cohérents, y compris base absente, espace insuffisant, copie invalide et restauration interrompue. Documenter la récupération après coupure entre les deux renommages.

**Validation** — 20 cycles consécutifs sur Windows local avec fermeture et réouverture, puis reproduction sur Linux équipé. Contrôler dans chaque cycle les trois collections, la valeur corrigée, l’oubli, l’isolement A/B et le document. Rejouer Qwen à froid et à chaud. Aucun succès annoncé avec recherche indisponible. Une panne simulée doit laisser l’ancienne base utilisable. Ne pas interpréter 20 succès comme une garantie absolue.

### Phase 11 — Garantir le résultat des mutations · P0

1. **11.1** Définir les états en attente, en cours, validé, annulé, échoué et résultat indéterminé. Distinguer l’ID du message de celui d’une opération qui continue après approbation.
2. **11.2** Vérifier l’annulation avant tout engagement. Après engagement, permettre une consultation durable du résultat et une nouvelle tentative idempotente. Commencer par ajout, édition et oubli de faits.
3. **11.3** Journaliser le changement de génération documentaire et les invalidations restantes. Préserver les échanges tant que la publication n’est pas acquise. Filtrer les versions inactives dès la bascule.
4. **11.4** Étendre les contrôles aux fichiers et aux sauvegardes. Comparer l’état avant, à la réponse, après fin du travail délégué et après redémarrage.

**Validation** — injecter timeout, refus, déconnexion et interruption avant et après validation. Chaque ID doit correspondre à un seul effet vérifiable. Aucun échange perdu si le manifeste échoue, aucune ancienne référence rappelée après succès. Tester deux connexions en concurrence et une reprise après redémarrage.

### Phase 12 — Vérifier les réponses avec les sources · P1

1. Identifier action, source, destination et format séparément. Une demande de JSON ou de code ne supprime pas une lecture explicite.
2. Établir pour chaque tour les sources nécessaires et le résultat attendu. Empêcher une affirmation sur un fichier non lu. Autoriser une explication d’absence et une demande de précision.
3. Conserver les preuves entre demande et approbation. Vérifier les ajouts sans perte d’ordre ni de doublons. Contrôler les réponses diffusées avant de présenter une action comme réalisée.
4. Distinguer compilation du Python, tests fonctionnels et exécution réelle. Laisser l’exécution désactivée sans environnement isolé.

**Validation** — 24 cas nouveaux FR/EN, dont exemple autonome, exemple fondé sur fichier, comparaison, fichier absent, lecture partielle, ajout et conflit. Injecter aussi une réponse sans appel. Pour a.txt, exiger une lecture réussie et la valeur 7711 dans le JSON. Zéro affirmation de lecture ou écriture réussie sans preuve. Rejouer les six tours historiques.

### Phase 13 — Unifier l’indexation et la mémoire · P1

1. Utiliser une identité de source commune pour fichier, dossier, déplacement et suppression. Séparer fichier vide, illisible, supprimé et inchangé. Produire un aperçu des doublons avant toute migration.
2. Envoyer les imports par dossier dans le même parcours que les fichiers. Borner la mémoire, contrôler la source avant publication et éviter le recalcul des embeddings inchangés.
3. Propager les références utiles des tours précédents et des reprises. Vérifier les corrections tardives, la purge par lots et la non-réapparition des oublis dans la base active.
4. Constituer un corpus bilingue de recherche incluant homonymes, ports proches, corrections et questions sans réponse. Mesurer séparément la recherche et la génération.

**Validation** — une seule version active après les parcours dossier ↔ fichier, aucune donnée périmée après vidage confirmé. Zéro fuite entre conversations. Mesurer taux de bonne source en première position, rappels injustifiés, durée et pic mémoire à 100, 1 000 puis 10 000 fragments synthétiques avant d’autoriser un import massif.

### Phase 14 — Assurer la continuité du service · P1

1. Mettre les commandes de mémoire, les demandes ordinaires et les reprises sous une gestion commune des erreurs et des délais. Une panne récupérable doit rester limitée à la requête.
2. Ajouter un délai indépendant dans le client de test. Vérifier un seul événement terminal par ID, y compris surcharge, annulation et rupture du flux Ollama.
3. Mesurer l’attente GPU et les opérations Chroma simultanées. Fixer la limite globale en fonction de ces mesures. Éviter qu’un travail abandonné continue à occuper une place sans limite.
4. Tester le démarrage hors ligne, l’arrêt et la reprise d’Ollama ainsi que la fermeture de l’application avec des tâches actives.

**Validation** — provoquer une panne sur memories, obtenir une erreur attribuée au bon ID, puis une réponse sur la même connexion ou une fermeture explicite documentée. Aucun blocage à 1, 2 et 4 connexions. Objectifs initiaux à chaud sur RTX 2070 Super, premier texte médian ≤ 2 s sur demandes simples et p95 total ≤ 30 s sur demandes ordinaires hors attente humaine.

### Phase 15 — Mesurer la qualité à chaque version · P1

1. Dès la phase 10, conserver les reproductions. Ici, réunir les contrôles dans un seul outil avec modèle, commit, configuration, événements, outils proposés et exécutés, état final, premier texte et durée totale. Utiliser des données fictives.
2. Constituer 50 scénarios fixes et un lot inédit séparé. Répartition proposée du pilote, 8 demandes simples et code, 10 fichiers, 6 mixtes, 8 multi-tours, 10 mémoire et 8 incidents ou charges.
3. Classer le premier défaut par modèle, routage, outil, stockage, orchestration ou protocole. Mesurer aussi la qualité du contenu avec des références indépendantes. Ne pas compter les approbations comme des succès supplémentaires.
4. Garder la CI hébergée sur Windows et Linux et lancer séparément les contrôles GPU sur machine équipée. Conserver les rapports expurgés et lister les cas ignorés.

**Validation** — au moins 45/50 scénarios valides et aucun incident d’intégrité. Arrêt après deux dépassements consécutifs ou dès une mutation injustifiée. Corriger puis rejouer les cas invalides. Passer à 100 puis 200 uniquement après validation du pilote. Aucun lancement de 1 000 requêtes par défaut.

### Phase 16 — Préparer l’exploitation durable · P2, obligatoire avant ouverture réseau

1. Réduire les divergences CLI/WebSocket. Séparer progressivement l’état du tour, la gestion des approbations et la production des événements, sous tests de contrat.
2. Documenter la rétention des conversations, sauvegardes et journaux. Prévoir un aperçu avant suppression et une procédure de restauration qui rappelle les conséquences sur les oublis.
3. Valider sur environnement dédié les configurations locale et proxy, les journaux sans contenu utilisateur et l’arrêt des outils isolés. Ne pas activer Docker ou le réseau pour les seuls besoins de cet audit.
4. Tester une installation vierge, une mise à jour des dépendances sur copie, le retour arrière et les commandes de maintenance depuis un autre répertoire.

**Validation** — installation reproductible, reprise après incident documentée et exécutée, aucune donnée sensible dans les rapports ordinaires. Tant que les contrôles réseau et l’isolation des comptes ne sont pas prouvés, maintenir le périmètre local mono-utilisateur.

## Ordre et limites

Commencer par 10.1. La première livraison doit fournir un cas de restauration rejouable, un diagnostic et une preuve de reprise. Différer le changement de modèle, un second moteur vectoriel, l’ajout d’outils et l’élargissement du contexte. Ces changements rendraient la comparaison plus difficile sans résoudre les défauts de cohérence constatés. Les phases 12 et 13 sont toutes deux nécessaires avant un nouveau gros import destiné à alimenter les réponses de Gnosis.
