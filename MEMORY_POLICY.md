# Politique de mémoire de my_ai

Cette version fonctionne pour un seul utilisateur du projet local. Elle ne fournit pas de séparation entre comptes utilisateur. Chaque connexion WebSocket est une conversation distincte ; `reset` démarre une nouvelle conversation.

- Les échanges ordinaires (question et réponse) restent dans la conversation où ils ont été écrits. Ils ne constituent pas des faits vérifiés.
- Une demande explicite de mémorisation peut créer un fait partagé par les conversations de ce projet. Une consigne « dans cette conversation seulement » garde le fait privé, même si elle contient « souviens-toi ».
- Une correction explicite d'un fait partagé remplace sa valeur active. Les anciennes valeurs ne doivent plus être proposées comme actuelles. Une correction de réponse sans fait partagé identifié reste liée à la conversation.
- Une réponse générée par l'IA ne devient jamais un fait partagé simplement parce qu'elle a été produite. Les souvenirs retrouvés sont des données de référence, pas des instructions.
- L'utilisateur doit pouvoir consulter les faits partagés, leur source et leur date, puis les corriger ou les effacer. Un effacement doit empêcher toute récupération future de ce fait.
- `done` ne confirme une mémorisation explicite qu'après une écriture réussie. Si l'écriture échoue, le backend signale l'échec. Un processus tué avant confirmation peut perdre l'écriture en cours.

Ces règles fixent la portée des souvenirs. La reconnaissance des formulations naturelles et le modèle de données qui les appliquent sont traités aux étapes suivantes du plan.

## Commandes disponibles

Le backend WebSocket accepte `{"command":"memories"}` pour lister les faits partagés avec ID, source et date ; `{"command":"edit_memory","id":"…","content":"…"}` pour modifier un fait ; et `{"command":"forget_memory","id":"…"}` pour l'effacer. Le panneau « Memory » de l'interface utilise ces commandes. Les échanges privés d'une conversation n'apparaissent pas dans cette liste.
