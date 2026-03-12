# SKOB RESA v2 — PWA + Notifications push (gratuit)

Fonctionnalités :
- Réservations en ligne
- Notifications push gratuites client + staff (Web Push VAPID)
- Espace client anonyme (sans compte)
- Interface admin (réponse, paramètres, horaires, messages)
- PWA installable (manifest + service worker)

## Démarrage local

```bash
python -m venv .venv
source .venv/bin/activate  # Windows: .venv\\Scripts\\activate
pip install -r requirements.txt
python app.py
```

Ouvrez http://127.0.0.1:5000, acceptez les notifications quand le navigateur vous les propose.

## Déploiement Render (gratuit)
- Build command : `pip install -r requirements.txt`
- Start command : `gunicorn app:app`
- Variables d'environnement recommandées :
  - `FLASK_ENV=production`
  - `SECRET_KEY=une-cle-secrete`
  - `ADMIN_PASSWORD=un-mot-de-passe`
  - `RESTAURANT_NAME=SKOB`
  - (optionnel) `VAPID_PUBLIC_KEY` et `VAPID_PRIVATE_PEM_PATH` si vous ne voulez pas utiliser les fichiers `push_keys/*`.

## Clés VAPID
Des clés VAPID ont été **déjà générées** et sont stockées dans `push_keys/` :
- `vapid_public.txt` (clé publique base64 url-safe)
- `vapid_private.pem`

Le front s'abonne en utilisant la clé publique. Le backend signe les envois avec la clé privée.

## Personnalisation
- Logo : `static/img/logo.png`
- Icônes PWA : `static/img/icon-192.png`, `static/img/icon-512.png`
- Styles : `static/style.css`
- Messages : via **/admin/settings** en JSON
- Horaires : via **/admin/settings** en JSON

## Notes
- Les notifications push nécessitent l'autorisation de l'utilisateur. Sur iOS, elles fonctionnent via Safari (iOS 16.4+) et via les PWA installées.
- Si vous testez en local, utilisez `http://localhost` ou `https://` pour que le navigateur autorise les push.
