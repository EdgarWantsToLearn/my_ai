# Plan d'amélioration de la mémoire

Date : 11 décembre 2026.
Statut : reporté, à reprendre à la demande de l'utilisateur.

Ce document conserve le plan convenu. Il ne signifie pas que les tests ou
les corrections ci-dessous ont été réalisés. Aucun développement de la
mémoire n'est engagé par sa sauvegarde.

## Objectif

Permettre à my_ai de retrouver des informations utiles, de tenir compte des
corrections et de conserver les souvenirs après redémarrage, sans mélanger
les conversations ni présenter une ancienne réponse du modèle comme un fait.
Conserver qwen3:4b-instruct avec la RTX 2070 Super pour les essais réels.

## 1. Établir un état initial reproductible

- [ ] Relire le fonctionnement actuel dans agent/memory.py, agent/core.py,
      server.py, main.py et config.py.
- [ ] Utiliser une base de test isolée avec des informations fictives ;
      préserver la base personnelle existante.
- [ ] Faire mémoriser une information, puis la demander dans une nouvelle
      conversation et après redémarrage du backend.
- [ ] Corriger cette information et vérifier que la nouvelle valeur prévaut.
- [ ] Demander une information jamais fournie et vérifier que l'IA reconnaît
      qu'elle ne la connaît pas.
- [ ] Tester deux conversations distinctes et préciser quelles informations
      doivent être partagées ou rester propres à une session.

## 2. Vérifier la recherche en français

- [ ] Tester des formulations naturelles en français et en anglais, avec
      reformulations et sans dépendre d'un mot-clé comme « remember ».
- [ ] Distinguer les étapes : information enregistrée, recherche déclenchée,
      souvenirs retrouvés, contexte transmis au modèle, réponse finale.
- [ ] Vérifier qu'une question sans lien ne récupère pas des souvenirs inutiles.

## 3. Définir les règles de mémorisation avec l'utilisateur

- [ ] Définir ce qui est enregistré automatiquement et ce qui nécessite une
      demande explicite de mémorisation.
- [ ] Distinguer les faits déclarés par l'utilisateur, ses préférences, les
      informations de projet et les réponses potentiellement erronées de l'IA.
- [ ] Définir la priorité des corrections, la portée par utilisateur/projet/
      session et les règles de conservation.
- [ ] Prévoir comment consulter, modifier et supprimer un souvenir, et comment
      vérifier qu'un souvenir supprimé n'est plus utilisé.

## 4. Corriger les problèmes observés

- [ ] Corriger les mécanismes généraux de sauvegarde et de recherche à partir
      des échecs reproduits, sans réponses codées pour les exemples de test.
- [ ] Traiter les contradictions et l'obsolescence des informations.
- [ ] Vérifier l'isolation des sessions, les écritures concurrentes et la
      persistance avant fermeture ou redémarrage.
- [ ] Rendre les erreurs de stockage/recherche observables plutôt que les
      confondre avec une absence de souvenirs.
- [ ] Limiter le contexte mémoire au budget réellement disponible du modèle.
- [ ] Garder les souvenirs comme données de référence, sans leur permettre
      de remplacer les instructions ni d'autoriser des actions.

## 5. Valider sur le backend réel

- [ ] Ajouter des tests ciblés pour chaque problème confirmé.
- [ ] Rejouer les mêmes scénarios avant/après via le backend avec le vrai
      modèle Qwen ; vérifier effectivement son utilisation du GPU.
- [ ] Afficher les messages, les éventuels outils utilisés, les souvenirs
      enregistrés/retrouvés et les réponses exactes.
- [ ] Vérifier la persistance après redémarrage, la correction, l'oubli et
      l'isolation entre sessions selon les règles retenues.
- [ ] Rejouer les tests existants appropriés et un scénario de lecture ou de
      modification de fichier pour vérifier l'absence de régression.
- [ ] Produire un bilan avant/après avec les limites restantes.

## Pistes issues de la lecture initiale, à confirmer

Ces observations ne constituent pas encore un diagnostic validé par des tests.

- Le déclenchement de la recherche mémoire paraît dépendre de mots-clés
  anglais dans _should_use_rag ; vérifier les demandes naturelles en français.
- L'objet mémoire est partagé et save_exchange utilise une session « default »
  par défaut ; vérifier la portée effective des souvenirs et du dernier échange.
- Les sauvegardes asynchrones et certaines exceptions ignorées pourraient
  masquer un échec ; vérifier leur comportement à l'arrêt du processus.
- Le reset pendant une tâche active mérite un test : une nouvelle conversation
  ne doit pas être supposée vide sans le vérifier.
- Comparer les budgets de contexte configurés à la fenêtre réellement utilisée.
- Examiner la compatibilité des embeddings existants avant toute migration ;
  ne pas effacer automatiquement une collection pour résoudre une incompatibilité.
- Vérifier l'accès aux corrections depuis le backend et l'interface, au-delà
  du mécanisme disponible en ligne de commande.

## Point de reprise

Commencer par l'étape 1 et les tests isolés, puis présenter les résultats et
les choix de mémorisation à trancher avant de modifier leur politique.
Aucun nouveau modèle ni base vectorielle supplémentaire n'est décidé à ce stade.
