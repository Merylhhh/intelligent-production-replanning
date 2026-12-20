"""Generer quatre fiches autonomes HTML/Markdown, puis PDF avec Chromium local."""
from pathlib import Path
from html import escape

ROOT = Path(__file__).resolve().parents[1]
OUT = ROOT / 'docs' / 'fiches'

CSS = '''@page{size:A4;margin:14mm}*{box-sizing:border-box}body{font-family:Arial,sans-serif;color:#18304e;margin:0;font-size:10px;line-height:1.45}h1{font-size:24px;line-height:1.15;margin:8px 0 12px}h2{font-size:13px;margin:17px 0 6px}p{margin:5px 0 9px}.eyebrow{color:#3779bd;font-size:9px;letter-spacing:1.6px;text-transform:uppercase;font-weight:bold}.intro{padding:11px 14px;background:#eef4fb;border-left:3px solid #3979d6;margin:12px 0}.note{padding:9px 12px;background:#f4f6f9;margin:10px 0;border-radius:5px}.footer{margin-top:14px;border-top:1px solid #dce3ed;padding-top:7px;color:#6c7d91;font-size:8px}table{border-collapse:collapse;width:100%;font-size:9px;line-height:1.4}th{text-align:left;color:#fff;background:#18304e;padding:7px}td{vertical-align:top;border-bottom:1px solid #e1e7ef;padding:7px}tbody tr:nth-child(even){background:#f5f7fa}tr{break-inside:avoid}ul{padding-left:17px;margin:5px 0 10px}.page{break-before:page}.small{font-size:9px;color:#52657d}svg{width:100%;height:auto}code{font-family:Consolas,monospace;font-size:9px}'''


def table(headers, rows):
    return '<table><thead><tr>'+''.join('<th>'+escape(x)+'</th>' for x in headers)+'</tr></thead><tbody>'+''.join(
        '<tr>'+''.join('<td>'+escape(str(x))+'</td>' for x in row)+'</tr>' for row in rows)+'</tbody></table>'


def markdown_table(headers, rows):
    line=lambda row:'| '+' | '.join(str(x).replace('|','/') for x in row)+' |'
    return '\n'.join([line(headers),line(['---']*len(headers)),*(line(row) for row in rows)])


def save(stem, number, title, body, markdown):
    footer='<div class="footer">Intelligent Production Replanning System · Atelier workflow · État du MVP vérifié le 19 novembre 2026</div>'
    html='<!doctype html><html lang="fr"><meta charset="utf-8"><title>'+escape(title)+'</title><style>'+CSS+'</style><body><div class="eyebrow">Fiche '+str(number)+' / 4 · Engineering challenge</div><h1>'+escape(title)+'</h1>'+body+footer+'</body></html>'
    (OUT/(stem+'.html')).write_text(html,encoding='utf-8')
    (OUT/(stem+'.md')).write_text('# Fiche '+str(number)+' — '+title+'\n\n'+markdown+'\n',encoding='utf-8')


def diagram():
    parts=['<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 960 780" role="img" aria-label="Workflow de détection, replanification et validation"><defs><marker id="arrow" viewBox="0 0 10 10" refX="9" refY="5" markerWidth="6" markerHeight="6" orient="auto-start-reverse"><path d="M 0 0 L 10 5 L 0 10 z" fill="#657d99"/></marker></defs>']
    def box(x,y,w,text,color='#eef4fb'):
        parts.append(f'<rect x="{x}" y="{y}" width="{w}" height="48" rx="7" fill="{color}" stroke="#c5d4e6"/><text x="{x+w/2}" y="{y+29}" font-family="Arial" font-size="14" text-anchor="middle" fill="#18304e">{escape(text)}</text>')
    def arrow(x1,y1,x2,y2):
        parts.append(f'<path d="M{x1} {y1} L{x2} {y2}" stroke="#657d99" stroke-width="1.8" fill="none" marker-end="url(#arrow)"/>')
    def note(x,y,text):
        parts.append(f'<text x="{x}" y="{y}" font-family="Arial" font-size="12" fill="#65758a">{escape(text)}</text>')
    left=[(10,'N1 · Recevoir / simuler les mesures'),(92,'N2 · Valider les données'),(174,'N3 · Stocker les observations')]
    for y,t in left:box(35,y,360,t)
    arrow(215,58,215,92);arrow(215,140,215,174)
    note(290,162,'Invalide → rejet explicite')
    arrow(215,222,115,264);arrow(215,222,315,264)
    box(20,264,185,'N4 · Règles simples');box(225,264,185,'N4 · EWMA')
    arrow(115,312,215,354);arrow(315,312,215,354)
    box(35,354,360,'N5 · Alerte, preuve et gravité')
    arrow(215,402,215,438)
    box(35,438,360,'N6 · Politique et analyse d’impact')
    note(40,509,'Sans impact / historique / obsolète → conserver ou différer')
    arrow(215,486,215,542)
    box(35,542,360,'Confirmation ou AUTO_STOP autorisé','#fff4e4')
    note(40,613,'EWMA : confirmation humaine toujours requise')
    arrow(215,590,215,652)
    box(35,652,360,'N7 · Créer / analyser l’événement')
    parts.append('<path d="M395 676 L468 676 L468 34 L550 34" stroke="#657d99" stroke-width="1.8" fill="none" marker-end="url(#arrow)"/>')
    right=[(10,'N8 · Jumeau et passé figé'),(112,'N9 · Calculer un nouveau planning'),(250,'N10 · Contraintes et KPI'),(352,'N11 · Comparer les plans A / B'),(454,'N12 · Décision humaine')]
    for y,t in right:box(550,y,360,t)
    arrow(730,58,730,112);arrow(730,160,730,250)
    note(555,190,'Aucun résultat exploitable : tentative FAILED')
    note(555,209,'et référence conservée, obsolescence signalée')
    arrow(730,298,730,352);arrow(730,400,730,454)
    arrow(730,502,635,556);arrow(730,502,830,556)
    box(540,556,185,'Accepter','#eaf5ee');box(745,556,185,'Rejeter','#fff4e4')
    note(545,628,'Revalider et appliquer');note(750,628,'Conserver la référence')
    arrow(635,604,730,662);arrow(830,604,730,662)
    box(550,662,360,'Historique et traçabilité')
    note(35,753,'Deux analyses complémentaires : exécution séquentielle dans le MVP, parallélisation future possible.')
    parts.append('</svg>')
    return ''.join(parts)


def build():
    OUT.mkdir(parents=True,exist_ok=True)
    feature='Détecter un arrêt machine à partir de mesures simulées, proposer un nouveau planning et le soumettre à validation humaine.'
    body='<div class="intro"><strong>Fonctionnalité choisie.</strong> '+feature+'</div>'+diagram()
    body+='<div class="note"><strong>Préconditions :</strong> usine initialisée, planning de référence appliqué, ressources et commandes cohérentes.<br><strong>Valeur métier :</strong> réagir à une perturbation en conservant le travail déjà effectué et le contrôle du planificateur.</div>'
    md=feature+'\n\n```text\nMesures → validation → stockage → règles + EWMA → alerte → politique\n→ événement → jumeau / passé figé → calcul → validation / KPI\n→ comparaison → décision humaine → historique\n```\n\nBranches : données invalides → rejet ; absence d’impact ou référence obsolète → conservation/différé ; EWMA → confirmation ; arrêt impactant en AUTO_STOP → événement ; échec de calcul ou rejet humain → référence conservée.\n\nConvergence : règles et EWMA alimentent la même politique ; acceptation et rejet alimentent le même historique. Le parallélisme est logique : les analyses restent séquentielles dans le MVP.\n\nPréconditions : usine initialisée et référence appliquée.\n\nValeur métier : réagir à une perturbation sans effacer le travail déjà réalisé.'
    save('01-workflow',1,'Workflow de replanification',body,md)

    headers=['Nœud / objectif','Entrées','Sorties','Technologie','Validation']
    rows=[
      ['N1 · Acquisition\nObtenir les observations','Machine, scénario ou import','Mesures horodatées et source','Python / FastAPI','SIMULATED ou IMPORTED ; aucun matériel déclaré connecté'],
      ['N2 · Validation\nÉcarter les incohérences','Mesures + paramètres','Lot accepté ou erreur','Pydantic','Machine connue, valeurs finies et bornées, fuseau, cohérence temps/origine'],
      ['N3 · Stockage\nConserver le flux','Lot valide + état précédent','Mesures et état persistant','PostgreSQL / SQLAlchemy','Transaction atomique, chronologie et doublons contrôlés'],
      ['N4 · Détection\nIdentifier arrêt ou dérive','Mesure + état + seuils','Règles, EWMA, limites','Python / EWMA','Chauffe et dépassements consécutifs ; dérive ≠ panne'],
      ['N5 · Alerte\nExpliquer l’anomalie','Résultat + preuves','Alerte liée à la mesure','Service / PostgreSQL','Déduplication et émission au début d’un épisode'],
      ['N6 · Politique\nJustifier l’action','Alerte + plan + horloge','Décision, impact et motif','Politique Python','Horizon, référence à jour, absence d’antidatage, chevauchements'],
      ['N7 · Événement\nDéclarer la perturbation','Décision + confirmation si requise','Événement analysé et lié','Event Manager','Ressource/durée valides ; confirmation répétée sans duplication'],
      ['N8 · Préparation\nPréserver l’historique','Jumeau, événement et référence','Contraintes et passé figé','Services métier','Terminé inchangé ; en cours : début et ressources conservés'],
      ['N9 · Calcul\nConstruire une proposition','Contraintes, poids, budget','Affectations, horaires et statut','CP-SAT / EDD / ATC','Compatibilités, capacités, calendriers, durées et précédences'],
      ['N10 · Contrôle\nVérifier indépendamment','Proposition + référence','Erreurs, KPI, version','Validateur / PostgreSQL','Aucun planning invalide applicable'],
      ['N11 · Comparaison\nÉclairer la décision','Plans A/B et KPI','Gantt, différences, explications','Streamlit / Plotly','Versions identifiées ; périmètres différents signalés'],
      ['N12 · Décision\nAppliquer ou rejeter','Proposition, décision, commentaire','Référence ou rejet enregistré','FastAPI / PostgreSQL','Révision et parent à jour ; revalidation avant acceptation'],
    ]
    body='<div class="intro">Contrat de chaque étape : objectif, données échangées, technologie et condition de validité.</div>'
    body+='<h2>Acquisition, détection et politique</h2>'+table(headers,rows[:6])
    body+='<div class="page"></div><div class="eyebrow">Fiche 2 / 4 · Suite</div><h1>Contrats des nœuds</h1><h2>Événement, calcul et décision</h2>'+table(headers,rows[6:])
    body+='<div class="note"><strong>Invariant :</strong> créer un événement ou calculer une proposition ne suffit jamais à appliquer le nouveau planning. Une acceptation explicite est nécessaire.</div>'
    save('02-contrats-des-noeuds',2,'Contrats des nœuds',body,markdown_table(headers,rows)+'\n\nInvariant : aucun nouveau planning appliqué sans acceptation explicite.')

    headers=['Dimension','Protection implémentée','Limite / suite proposée']
    rows=[
      ['Timeout','Connexion PostgreSQL : 5 s. Budget CP-SAT configurable ; processus limité au budget + 20 s. HTTP métier : 330 s.','Ce ne sont pas des garanties de latence totale : les attentes en base et la persistance s’ajoutent.'],
      ['Retry','Pas de relance automatique des mutations. Rejeu des mesures avec mêmes identifiants ; confirmation d’alerte rejouable.','Ajouter des clés d’idempotence aux autres commandes avant des retries automatiques.'],
      ['Fallback','Échec natif, timeout ou résultat invalide : UNKNOWN / FAILED, référence conservée. EDD et ATC sélectionnables explicitement.','Aucune substitution silencieuse de CP-SAT. Une référence obsolète reste à revalider.'],
      ['Idempotence','Mesure identique déjà reçue : ignorée sans redétection. Identifiant avec contenu différent : conflit. Même alerte confirmée : même événement.','Les générations de planning et événements manuels ne sont pas tous idempotents. Consulter l’historique en cas de réponse perdue.'],
      ['Atomicité / concurrence','Transaction par requête ; lot annulé à l’erreur ; verrou PostgreSQL ; contrôle de révision et parent avant acceptation.','Le calcul garde le verrou ; prévoir une file de tâches si le volume augmente.'],
      ['Journalisation','Mesures, preuves, politiques, événements, versions et décisions conservés avec leurs liens.','Traçabilité métier disponible ; logs techniques structurés et identifiant de requête à compléter.'],
    ]
    body='<div class="intro"><strong>Principe :</strong> ne jamais appliquer une proposition invalide et ne jamais masquer un échec en annonçant un résultat réussi.</div>'+table(headers,rows)
    body+='<h2>Points de contrôle</h2><ul><li>Schéma vérifié par /api/health ; données invalides rejetées.</li><li>EWMA : examen humain ; AUTO_STOP limité aux arrêts admissibles avec impact.</li><li>Acceptation : contrôle indépendant relancé ; rejet : référence conservée.</li><li>Tests exécutés sur une base distincte ; données de test annulées par rollback.</li></ul>'
    body+='<div class="note"><strong>Preuve disponible :</strong> rapport du 19 novembre : 138 tests réussis, aucun ignoré, un avertissement de dépréciation HTTP.<br>Chaîne auditée : mesure → alerte → événement → proposition → décision.</div>'
    save('03-plan-de-fiabilite',3,'Plan de fiabilité',body,markdown_table(headers,rows)+'\n\nPreuve : rapport du 19 novembre, 138 tests réussis, aucun ignoré, un avertissement de dépréciation HTTP.\n\nChaîne auditée : mesure → alerte → événement → proposition → décision.')

    headers=['Choix','Justification pour le MVP','Alternative non nécessaire à ce stade']
    rows=[
      ['Python 3.12','Même langage pour services, détection, simulation et optimisation.','Ajouter plusieurs langages complexifierait l’intégration.'],
      ['FastAPI + Pydantic','API partagée, contrats validés et documentation des endpoints.','Des microservices séparés ne sont pas requis pour cette usine locale.'],
      ['PostgreSQL','Transactions, historique relationnel, JSONB et coordination des écritures.','SQLite n’est pas retenu ; une base distribuée ajouterait une complexité inutile.'],
      ['SQLAlchemy + Psycopg + Alembic','Accès aux données isolé, transactions et migrations versionnées.','Éviter du SQL dispersé dans l’interface ou une réinitialisation au démarrage.'],
      ['Règles + EWMA','Arrêt explicite et dérive progressive détectés de manière explicable.','CUSUM et Isolation Forest ne sont pas indispensables à cette première chaîne.'],
      ['OR-Tools CP-SAT','Modèle de contraintes et objectif pondéré ; optimalité seulement si prouvée.','Un algorithme génétique n’est pas nécessaire au premier moteur sous contraintes.'],
      ['EDD + ATC','Comparateurs concrets, rapides et explicables.','Aucune nécessité immédiate d’ajouter de nombreuses heuristiques.'],
      ['SimPy','Simulation temporelle des opérations, ressources et perturbations.','Gymnasium et un agent RL ne sont pas requis pour simuler ce workflow.'],
      ['Streamlit + Plotly','Interface locale, Gantt et mesures interactives reliés à l’API.','Un frontend React séparé n’est pas indispensable à la démonstration.'],
      ['Pytest','Vérification des contraintes, échecs, API, persistance et interface.','Les essais manuels seuls ne couvrent pas les régressions.'],
    ]
    body='<div class="intro"><strong>Architecture retenue :</strong> application modulaire locale, adaptée à un MVP démontrable et testable.</div>'+table(headers,rows)
    body+='<h2>Architecture d’exécution</h2><div class="note">Streamlit → FastAPI → services métier → PostgreSQL<br>Services d’optimisation → processus CP-SAT isolé</div>'
    body+='<p class="small">Kafka, Kubernetes et une architecture distribuée ne sont pas nécessaires au volume du MVP. Les capteurs physiques, OPC UA, ERP/MES et l’apprentissage par renforcement restent des évolutions. Ces choix sont des décisions de périmètre, pas un jugement général sur ces technologies.</p>'
    save('04-justification-technologique',4,'Justification technologique',body,markdown_table(headers,rows)+'\n\nArchitecture : Streamlit → FastAPI → services métier → PostgreSQL ; CP-SAT dans un processus isolé.\n\nCapteurs physiques, OPC UA, ERP/MES et RL restent futurs. Kafka et Kubernetes ne sont pas nécessaires au volume du MVP.')


def pdfs():
    from playwright.sync_api import sync_playwright
    with sync_playwright() as p:
        browser=p.chromium.launch(headless=True)
        for path in sorted(OUT.glob('*.html')):
            page=browser.new_page()
            page.goto(path.as_uri(),wait_until='load')
            page.pdf(path=str(path.with_suffix('.pdf')),prefer_css_page_size=True,print_background=True)
            print(path.with_suffix('.pdf').name,flush=True)
            page.close()
        browser.close()


if __name__=='__main__':
    build()
    pdfs()
