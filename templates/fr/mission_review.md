Relecture en équipe de [tout le projet / la branche … / la PR n° …].

1. Lance 4 sous-agents en lecture seule, en parallèle, chacun avec un angle : (a) ergonomie et clarté (interface, messages, docs), (b) simplicité du code (doublons, code mort, complexité inutile), (c) cas limites et erreurs (entrées vides, énormes ou fausses, échecs avalés sans rien dire), (d) sécurité (secrets, injections, permissions, données envoyées dehors). Chacun lit la cible, ne modifie rien, et rend au plus 10 constats : fichier et ligne, le problème en une phrase, son degré de certitude.
2. Vérifie toi-même chaque constat dans le code et écarte les faux.
3. Corrige les vrais, les plus graves d'abord, chacun avec son test, sauf en mode analyse. Ne commite que si les règles du projet le permettent.
4. Message final : trouvé, corrigé, laissé (avec la raison), et les faux constats écartés.
