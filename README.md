# 🛋️ Gaskiyar Kaya 🇳🇪

**L'expert meuble IA du Niger : une photo suffit pour connaître l'état d'un meuble d'occasion, son juste prix et la façon de le négocier.** Propulsé par Google Gemini.

👉 **[Ouvrir l'application](https://market-scanner-niger.streamlit.app)**

## 📖 À propos

**Gaskiyar Kaya** (*« La vérité du matériel »* en haoussa) est une application web pensée d'abord pour le téléphone, qui sécurise l'achat de meubles d'occasion au Niger.

Au marché de **Katako**, à **Wadata** ou sur **Facebook Marketplace**, ne vous faites plus avoir sur la qualité ou le prix : l'IA joue le rôle d'un menuisier expert dans votre poche. Elle juge l'état et les matériaux du meuble, estime sa valeur sur le marché de Niamey et vous dit jusqu'où négocier.

## ✨ Fonctionnalités

**L'analyse**
* 📸 **Analyse multi-photos** : jusqu'à 5 photos, prises avec la caméra (l'arrière s'ouvre automatiquement), choisies dans la galerie, ou les deux. Les captures d'écran d'une annonce conviennent aussi : plusieurs angles du même meuble, des gros plans de détail (tissu, pied, rayure...) ou les différentes pièces d'un même ensemble (salon 7 places, chambre à coucher...), même sans vue d'ensemble.
* 📝 **Précisions sur l'offre** : indiquez ce que propose le vendeur (« salon 7 places, table basse comprise », « matelas compris »...) pour une estimation de l'offre complète, même si les photos ne montrent pas tout.
* 📶 **Pensée pour les connexions lentes** : les photos sont allégées sur le téléphone avant l'envoi (quelques centaines de Ko au lieu de plusieurs Mo), et une coupure n'arrête pas l'analyse : le rapport s'affiche au retour du réseau.
* 🧬 **Matériaux et état** : la « vérité » sous le vernis (vrai cuir ou simili, bois massif ou contreplaqué), avec des notes de solidité, de qualité des matériaux et de facilité de restauration.
* 🛡️ **Filtre intelligent** : les photos qui ne montrent pas un meuble (moto, animal...) sont refusées, avec la raison du refus.
* 📐 **Guide de cadrage** : des conseils intégrés pour prendre la photo qui donne les meilleurs résultats.

**La décision**
* 🎯 **Verdict clair** : « Bonne affaire », « Prix correct » ou « Trop cher », toujours cohérent avec l'estimation de prix, avec l'écart chiffré en FCFA.
* 🤝 **Plan de négociation** : la 1ʳᵉ offre à proposer, le prix maximum à payer et les arguments concrets à utiliser face au vendeur.
* ✏️ **Prix modifiable dans le rapport** : le vendeur baisse son prix ? Corrigez-le, le verdict et la négociation se recalculent aussitôt, sans nouvelle analyse.
* 🔍 **À vérifier sur place** : les contrôles à faire avant de payer (tiroirs, termites, ressorts...), invisibles sur une photo.
* ⚖️ **Scénarios d'action** : réparer, rhabiller (housse, vernis) ou négocier ?
* 💡 **Estimation sans prix** : pas encore de prix du vendeur ? Obtenez la valeur estimée du meuble (pratique aussi pour vendre le vôtre).

**Le confort**
* 💬 **Partage WhatsApp en 1 clic** : envoyez le résumé (verdict, estimation, plan de négociation) à un proche pour avoir son avis, ou partagez/copiez-le.
* 🕘 **Historique de session** : retrouvez vos 5 dernières analyses, revoyez un rapport ou téléchargez le récapitulatif.
* 👍 **Avis utilisateur** : donnez votre avis sur chaque verdict ; il est enregistré avec l'analyse pour améliorer l'outil.
* 🔁 **Reprise en un clic** après une erreur, sans perdre les photos ni le prix saisis.
* 🧠 **Choix automatique du modèle Gemini** : le modèle rapide le plus récent. S'il est retiré, surchargé ou trop lent (plus de 12 secondes), un autre prend le relais.
* 🔒 **Ce que deviennent vos photos** : elles sont envoyées à Google Gemini pour l'analyse, puis effacées de l'application à la fin de votre visite. Sur une capture d'écran, masquez les noms et les numéros de téléphone.
* 🎨 **Design moderne** aux couleurs chaudes du Niger, du mobile au grand écran, avec mode sombre automatique et contrastes renforcés pour une lecture en plein soleil.

## 🚀 Comment l'utiliser ?

1. **Ouvrez l'application** sur votre téléphone : [market-scanner-niger.streamlit.app](https://market-scanner-niger.streamlit.app). Si une page « Zzzz » s'affiche en anglais, l'application est en veille (personne ne l'a ouverte depuis un moment) : touchez **Yes, get this app back up!** et patientez environ 30 secondes.
2. **Ajoutez une photo** : onglet **📸 Prendre Photo**, ou **📂 Galerie** (jusqu'à 5 photos en tout).
3. **Entrez le prix** demandé par le vendeur, en FCFA. *Facultatif* : sans prix, vous obtenez la valeur estimée du meuble.
4. *Facultatif* : précisez **ce que propose le vendeur** (ex : salon 7 places), surtout si les photos ne montrent pas tout.
5. Touchez **🔍 Lancer l'analyse**.
6. Lisez le verdict, suivez le plan de négociation (corrigez le prix dans le rapport s'il change), faites les vérifications indiquées, puis envoyez le résumé sur WhatsApp ou donnez votre avis avec 👍/👎.

> ℹ️ Les estimations sont indicatives et réalisées par une IA à partir de vos photos : vérifiez toujours le meuble sur place avant de payer.

## 🛠️ Installation locale (développeurs)

### Prérequis

* Python 3.10 ou plus récent recommandé (3.9 fonctionne, mais avec Streamlit 1.50 : les photos y sont moins nettes à la caméra, et celles de la galerie ne sont pas allégées avant l'envoi)
* Une clé API Google Gemini ([Google AI Studio](https://aistudio.google.com/))

### Étapes

1. **Cloner le dépôt et installer les dépendances :**

   ```bash
   git clone https://github.com/blakro/market-scanner-niger.git
   cd market-scanner-niger
   pip install -r requirements.txt
   ```

2. **Configurer la clé API** dans le fichier `.streamlit/secrets.toml` (exclu de git) :

   ```toml
   GOOGLE_API_KEY = "votre_clé_ici"
   ```

   Sans ce fichier, l'application propose de saisir la clé dans une section « Configuration Clé API ».

3. **Lancer l'application :**

   ```bash
   streamlit run app.py
   ```

### Essayer sans clé API

Un faux serveur Gemini répond toujours le même rapport, sans frais. Dans un premier terminal :

```bash
python tests/faux_gemini.py
```

Puis dans un second (n'importe quel texte convient comme clé API) :

```bash
GOOGLE_GEMINI_BASE_URL=http://127.0.0.1:9900 streamlit run app.py
```

### Tests

```bash
pip install -r requirements-dev.txt
python -m pytest
```

Ils n'appellent ni Gemini ni Google Sheets. GitHub les lance aussi à chaque pull request, sur Python 3.9, 3.11 et 3.13.

### Journal des analyses (optionnel)

Chaque analyse réussie peut ajouter une ligne à une feuille Google Sheets, en arrière-plan (le client n'attend pas l'écriture). Créez un [compte de service Google](https://docs.gspread.org/en/latest/oauth2.html), partagez la feuille avec son adresse (`client_email`, droit de modification), puis recopiez son fichier JSON dans `.streamlit/secrets.toml` :

```toml
[connections.gsheets]
spreadsheet = "https://docs.google.com/spreadsheets/d/..."
type = "service_account"
client_email = "...@....iam.gserviceaccount.com"
private_key = "-----BEGIN PRIVATE KEY-----\n...\n-----END PRIVATE KEY-----\n"
token_uri = "https://oauth2.googleapis.com/token"
# ... et les autres champs du fichier JSON
```

Ni les photos ni les précisions du client n'y sont enregistrées. L'onglet `Sheet1` (créé s'il n'existe pas) contient : `Date` (heure de Niamey), `Type_Meuble`, `Prix_FCFA` (le premier prix annoncé, vide si aucun), `Score_Global`, `Verdict_IA`, `Estimation_Min_FCFA`, `Estimation_Max_FCFA`, `ID_Analyse` et `Avis_Client` (👍/👎, renseigné quand le client donne son avis). Vous pouvez ajouter vos propres colonnes et lignes : l'application n'écrit que dans les cellules de ses analyses.

### Structure du projet

| Fichier | Rôle |
| --- | --- |
| `app.py` | L'interface Streamlit : formulaire, rapport, historique |
| `gaskiyar/gemini.py` | Appel à Gemini : consignes, choix du modèle, messages d'erreur |
| `gaskiyar/analyse.py` | Analyse en arrière-plan : une coupure réseau ne l'interrompt pas |
| `gaskiyar/rapport.py` | Lecture de la réponse, verdict, plan de négociation, résumé à partager |
| `gaskiyar/photos.py` | Préparation des photos (taille, orientation) |
| `gaskiyar/journal.py` | Journal Google Sheets |
| `gaskiyar/style.css`, `gaskiyar/page.js` | Apparence, et scripts exécutés dans le navigateur |
| `.streamlit/config.toml` | Réglages de Streamlit |
| `tests/` | Tests, avec un faux serveur Gemini |
| `requirements.txt`, `requirements-dev.txt` | Dépendances de l'application, et des tests |

## 📄 Licence

Distribué sous la licence **MIT**. Voir le fichier [LICENSE](LICENSE).

<div align="center">

Développé avec ❤️ pour le <b>Niger</b> 🇳🇪

</div>
