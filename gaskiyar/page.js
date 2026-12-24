// Ce que Streamlit ne sait pas faire et qui se règle dans le navigateur du client : textes en
// français, caméra arrière, photos allégées avant l'envoi. Installé une fois par page (voir
// PAGE_SCRIPT dans app.py).
//
// Attention : st.html supprime en entier un script qui contient « < » suivi d'une lettre, d'un
// « / » ou d'un « ! », même en commentaire. Donc pas de balise ici (tests/test_page.py le vérifie).
//
// win : fenêtre de l'application. config : maxDim, maxPhotos, shrink, orientationTest.
function gaskiyarPage(win, config) {
    const doc = win.document;
    const JPEG_QUALITY = 0.85;

    // --- LANGUE ET BARRE D'ADRESSE ---
    // Streamlit Cloud affiche l'application dans un cadre : la barre d'adresse et l'écran
    // d'accueil du téléphone suivent la page qui l'entoure. On règle les deux.
    const pages = [doc];
    try { pages.push(win.top.document); } catch (e) { /* cadre d'un autre site : inaccessible */ }
    const METAS = {
        'theme-color': '#ea580c',
        'apple-mobile-web-app-capable': 'yes',
        'apple-mobile-web-app-status-bar-style': 'black-translucent',
        'apple-mobile-web-app-title': 'Gaskiyar Kaya',
    };
    for (const page of pages) {
        page.documentElement.lang = 'fr';  // voix française pour la lecture de l'écran
        for (const [name, content] of Object.entries(METAS)) {
            if (page.querySelector(`meta[name="${name}"]`)) continue;
            const meta = page.createElement('meta');
            meta.name = name;
            meta.content = content;
            page.head.appendChild(meta);
        }
    }

    // --- TEXTES DE STREAMLIT EN FRANÇAIS ---
    // Majuscules comprises : « upload » est le nom d'une icône, à ne pas toucher.
    const FRENCH = {
        'Take Photo': '📸 Prendre la photo',
        'Clear photo': 'Reprendre la photo',
        'Uploading...': 'Envoi en cours…',
        'Upload failed': "L'envoi a échoué",
        'Switch camera': 'Changer de caméra',
        'This app would like to use your camera.': 'Autorisez la caméra pour photographier le meuble, ou choisissez une photo dans la galerie.',
        'Learn how to allow access.': 'Comment faire ?',
        'Upload': 'Choisir des photos',
        'Browse files': 'Choisir des photos',
        'Add files': 'Ajouter des photos',
        'file upload': 'choix des photos',
        'files': 'vos photos',
        'Drag and drop': 'Glissez',
        'here': 'ici',
    };
    const french = (text) => {
        const known = FRENCH[text.trim()];
        if (known) return text.replace(text.trim(), known);
        return text
            .replace(/(?:Limit )?(\d+)MB per file/, '$1 Mo maximum par photo')
            .replace(/^Remove (?=.+\.\w+$)/, 'Retirer ');
    };
    function translate() {
        for (const widget of doc.querySelectorAll('[data-testid="stCameraInput"], [data-testid="stFileUploader"]')) {
            const texts = doc.createTreeWalker(widget, 4);  // 4 : seulement les textes
            while (texts.nextNode()) {
                const node = texts.currentNode, text = french(node.nodeValue);
                if (text !== node.nodeValue) node.nodeValue = text;
            }
            for (const el of widget.querySelectorAll('[aria-label]')) {
                const label = el.getAttribute('aria-label'), text = french(label);
                if (text !== label) el.setAttribute('aria-label', text);
            }
        }
    }

    // --- CAMÉRA ---
    // Streamlit ouvre toujours la caméra « selfie » (avant), inutile pour un meuble, et ne permet
    // pas d'en choisir une autre. On inverse avant et arrière dans la demande faite au téléphone :
    // la caméra arrière s'ouvre directement, et le bouton « changer de caméra » reste juste.
    const CAMERA = '[data-testid="stCameraInput"]';
    const SWAP = { user: 'environment', environment: 'user' };
    const media = win.navigator.mediaDevices;
    // Caméra ouverte avant ce script, donc en mode selfie : voir switchFirstCamera. Si le script
    // est déjà passé, la caméra affichée est la bonne : la changer rouvrirait le mode selfie.
    const selfieCamera = media && !media.gkRearCamera ? doc.querySelector(CAMERA) : null;
    if (media && media.getUserMedia && !media.gkRearCamera) {
        media.gkRearCamera = true;
        const getUserMedia = media.getUserMedia.bind(media);
        media.getUserMedia = (request) => {
            const video = request && request.video;
            const side = video && SWAP[video.facingMode];
            if (!side || (selfieCamera && doc.querySelector(CAMERA) === selfieCamera)) return getUserMedia(request);
            return getUserMedia({ ...request, video: { ...video, facingMode: side } });
        };
    }
    function switchFirstCamera() {
        // Selon la version de Streamlit, l'identifiant est sur le bouton ou sur un élément qui
        // l'enveloppe (le toucher est alors sans effet).
        const target = selfieCamera && selfieCamera.querySelector('[data-testid="stCameraInputSwitchButton"]');
        if (!target || selfieCamera.dataset.gkRearCamera) return;
        selfieCamera.dataset.gkRearCamera = '1';
        (target.tagName === 'BUTTON' ? target : target.querySelector('button')).click();
    }

    // Streamlit encode les photos de la caméra en qualité maximale : 4 fois plus lourdes, sans
    // différence visible. Sur une connexion lente, c'est l'attente qui est 4 fois plus longue.
    const canvasType = win.HTMLCanvasElement.prototype;
    if (!canvasType.gkLightPhotos) {
        canvasType.gkLightPhotos = true;
        const toDataURL = canvasType.toDataURL;
        canvasType.toDataURL = function (type, quality) {
            return toDataURL.call(this, type, type === 'image/jpeg' && quality > JPEG_QUALITY ? JPEG_QUALITY : quality);
        };
    }

    function update() {
        translate();
        switchFirstCamera();
    }
    update();
    new win.MutationObserver(update).observe(doc.body, { childList: true, subtree: true, characterData: true });

    // --- PHOTOS DE LA GALERIE ALLÉGÉES AVANT L'ENVOI ---
    // Une photo de galerie pèse souvent 3 à 6 Mo, soit plus d'une minute et demie d'envoi pour 3
    // photos sur une connexion mobile lente (et des envois qui échouent). On intercepte la
    // sélection des fichiers (JPEG, PNG, WebP de plus de 300 Ko), on réduit chaque photo à maxDim
    // (orientation EXIF appliquée), puis on transmet les versions allégées à Streamlit. En cas de
    // souci, la photo d'origine part telle quelle. Non concernés (le décodage réduit côté serveur
    // prend alors le relais) : le glisser-déposer sur ordinateur et les navigateurs trop anciens.
    if (!config.shrink || win.gkPhotoShrink) return;
    win.gkPhotoShrink = true;
    // Navigateur trop ancien pour remplacer les fichiers d'un champ : on ne touche à rien.
    try { new win.DataTransfer(); } catch (e) { return; }
    const MIN_BYTES = 300 * 1024;
    const SHRINKABLE = /^image\/(jpeg|png|webp)$/;

    // La photo réduite perd ses métadonnées : on ne réduit que si le navigateur redresse lui-même
    // les photos selon l'EXIF (Chrome 81+, Safari 13.1+...). Sinon, les photos d'origine partent et
    // le serveur les redresse.
    let orientationOK = false;
    const probe = new win.Image();
    probe.onload = () => { orientationOK = probe.naturalWidth === 1 && probe.naturalHeight === 2; };
    probe.src = config.orientationTest;

    async function shrink(file) {
        if (!SHRINKABLE.test(file.type) || file.size < MIN_BYTES) return file;
        const url = win.URL.createObjectURL(file);
        try {
            const img = new win.Image();
            img.src = url;
            await img.decode();
            const scale = Math.min(1, config.maxDim / Math.max(img.naturalWidth, img.naturalHeight));
            const canvas = doc.createElement('canvas');
            canvas.width = Math.round(img.naturalWidth * scale);
            canvas.height = Math.round(img.naturalHeight * scale);
            const ctx = canvas.getContext('2d');
            ctx.fillStyle = '#ffffff';  // fond blanc : la transparence deviendrait noire en JPEG
            ctx.fillRect(0, 0, canvas.width, canvas.height);
            ctx.drawImage(img, 0, 0, canvas.width, canvas.height);
            const blob = await new Promise((resolve) => canvas.toBlob(resolve, 'image/jpeg', JPEG_QUALITY));
            if (!blob || blob.size >= file.size) return file;
            const name = file.name.replace(/\.[^.]+$/, '') + '.jpg';
            return new win.File([blob], name, { type: 'image/jpeg', lastModified: file.lastModified });
        } catch (e) {
            return file;
        } finally {
            win.URL.revokeObjectURL(url);
        }
    }

    function note(uploader, text) {
        const el = doc.createElement('div');
        el.className = 'gk-shrink-note';
        el.textContent = text;
        uploader.after(el);
        return el;
    }

    // Streamlit lit la sélection sur l'événement "change" ; "input" est bloqué aussi, par
    // précaution, pour qu'une future version ne reçoive pas les photos d'origine.
    async function onSelect(event) {
        const input = event.target;
        if (!input || input.tagName !== 'INPUT' || input.type !== 'file') return;
        const uploader = input.closest('[data-testid="stFileUploader"]');
        if (!uploader || input.dataset.gkShrunk) return;  // nos propres événements
        const files = Array.from(input.files || []);
        if (!orientationOK || !files.some((f) => f.size >= MIN_BYTES && SHRINKABLE.test(f.type))) return;
        event.stopImmediatePropagation();
        if (event.type !== 'change') return;
        const wait = note(uploader, '⏳ Préparation des photos…');
        try {
            // L'app n'analyse que les premières photos : inutile de traiter et d'envoyer les
            // autres sur une connexion lente.
            const shrunk = [];
            for (const f of files.slice(0, config.maxPhotos)) shrunk.push(await shrink(f));  // une à la fois : mémoire du téléphone
            const dt = new win.DataTransfer();
            shrunk.forEach((f) => dt.items.add(f));
            input.files = dt.files;
            if (files.length > config.maxPhotos) {
                const info = note(uploader, `ℹ️ ${config.maxPhotos} photos maximum : seules les ${config.maxPhotos} premières sont gardées.`);
                setTimeout(() => info.remove(), 6000);
            }
        } catch (e) {
            // Imprévu : les photos d'origine sont transmises plutôt que perdues.
        } finally {
            wait.remove();
            input.dataset.gkShrunk = '1';
            input.dispatchEvent(new win.Event('input', { bubbles: true }));
            input.dispatchEvent(new win.Event('change', { bubbles: true }));
            delete input.dataset.gkShrunk;
        }
    }
    win.addEventListener('input', onSelect, true);
    win.addEventListener('change', onSelect, true);
}
