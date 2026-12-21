# Indexation et mémoire du backend

## Contrôler les sources

Exécuter les commandes depuis la racine du dépôt. Le premier contrôle lit uniquement
le manifeste local. Il cherche les alias et les préfixes de répertoire répétés.
Il ne couvre pas les anciennes lignes sans manifeste, les liens physiques ni
les copies de contenu sous des noms différents.

```powershell
python ingest.py --preview-duplicates
```

Aucune fusion automatique. Examiner chaque candidat avant de modifier une base.
Un import individuel ou par dossier publie une version par chemin résolu.
Une suppression physique du fichier ne retire pas implicitement sa version de la base.
Pour déplacer une source, déplacer d'abord le fichier sur disque et indiquer son
ancien chemin puis le nouveau à `--move-source`. Pour retirer explicitement
une source de l'index, utiliser `--remove-source` avec son chemin.

- Un fichier vide confirmé ou un tableau JSON vide retire les fragments actifs.
- Une lecture impossible, un JSON invalide ou un changement détecté pendant la
  préparation laisse la publication précédente visible.
- L'empreinte du contenu et le profil d'indexation permettent de sauter le calcul
  des embeddings d'une source inchangée. Après modification, les fragments identiques
  du même lot de 32 positions peuvent réutiliser leurs vecteurs.
- Un répertoire est parcouru fichier par fichier. Les lecteurs non incrémentaux
  acceptent au maximum 8 Mio en entrée. Les grands tableaux JSON sont lus par
  enregistrement, avec une limite de 8 Mio par enregistrement. Ces limites ne
  constituent pas un plafond de RAM, notamment pour le texte décompressé d'un PDF.

## Maintenance hors ligne

Arrêter le backend avant une purge. Pour compter sans supprimer les enregistrements,
utiliser les commandes suivantes.

```powershell
python clear_memory.py --preview
python clear_memory.py --preview --all
```

Le premier aperçu concerne les conversations. Le deuxième ajoute les corrections,
les résumés et les retours validés. La méthode `Memory.purge_private(cutoff)`
compte les enregistrements privés antérieurs à la date fournie. Elle exige
`confirm=True` pour supprimer par lots de 500 au plus. Une ancienne sauvegarde
peut encore contenir des informations oubliées dans la base active.

## Reproduire les mesures

Avec Ollama, Qwen et le modèle d'embeddings locaux disponibles, exécuter chaque
palier séparément. N'augmenter la taille qu'après contrôle du résultat précédent.

```powershell
python scripts/memory_benchmark.py 100 --generate
python scripts/memory_benchmark.py 1000 --generate
python scripts/memory_benchmark.py 10000 --generate
```

Chaque lancement utilise une nouvelle base temporaire. Une source synthétique et
un fait corrigé forment le corpus. Le temps d'indexation inclut la correction.
La recherche porte sur huit questions avec réponse et quatre sans réponse.
Le pic mémoire est le maximum résident du processus Python jusqu'à la fin des
recherches. Il exclut le processus Ollama, la VRAM et la génération qui suit.
La génération utilise le WebSocket du backend avec une conversation par question.
Les sorties brutes du modèle et les réponses finales sont comptées séparément.

Ce corpus mesure des recherches de ports en français et anglais. Il ne valide pas
la qualité générale de réponses longues, le traitement de milliers de sources
distinctes ni l'importation des jeux de données personnels.

### Mesures locales de la phase 13

Windows, RTX 2070 Super, Qwen3 4B Instruct et nomic-embed-text. Les valeurs
représentent une exécution réussie par taille. La reprise de recherche par nom
a été ajoutée au palier de 1 000 après un premier résultat de 5/8 en tête.
Les durées varient avec la charge et la fréquence du GPU.

| Fragments | Indexation | 12 recherches | Pic Python | Première source | Rappels injustifiés | Qwen brut | Backend |
|---:|---:|---:|---:|---:|---:|---:|---:|
| 100 | 2,29 s | 0,38 s | 100,12 Mio | 8/8 | 0/4 | 12/12 | 12/12 |
| 1 000 | 35,68 s | 1,88 s | 115,41 Mio | 8/8 | 0/4 | 12/12 | 12/12 |
| 10 000 | 381,84 s | 2,08 s | 162,63 Mio | 8/8 | 0/4 | 11/12 | 12/12 |

Au dernier palier, Qwen a proposé 4444 pour Neptune sans source. Le backend a
renvoyé UNKNOWN selon la consigne explicite du client. Ce contrôle s'applique
au premier tour sans contexte récupéré ni appel d'outil, avec une réponse de
repli explicite en un seul mot. Il peut aussi écarter une réponse de culture
générale lorsque la mémoire locale ne contient rien.

## Conservation et purge hors ligne

Les conversations et corrections persistent sans expiration automatique.
Arrêter tous les processus qui utilisent la base. Sans --apply, clear_memory.py
donne un aperçu sur une copie temporaire (prévoir la taille de la base en espace libre).
Avec --nuclear, l'aperçu compte seulement les fichiers et octets.
Après contrôle, python clear_memory.py --apply efface les conversations.
--all --apply ajoute les corrections et les résumés sélectionnés, sans purger
tous les documents ou faits. --nuclear --apply efface toute la base locale.
Aucune de ces commandes ne purge les sauvegardes ni les journaux externes.

Les cinq dernières sauvegardes gérées restent dans data/backups.
Les copies de sécurité avant restauration et les bases isolées après incident
nécessitent un examen manuel. Suivre [la reprise](RESTORE_RECOVERY.md).
Une restauration peut réintroduire des données oubliées. Avant remise en service,
réappliquer les oublis intervenus après la sauvegarde et vérifier leur absence.
Les sorties console redirigées restent sous la responsabilité de l'opérateur.
Limiter leur accès et les effacer après diagnostic. Les résumés CI expirent après 14 jours.
