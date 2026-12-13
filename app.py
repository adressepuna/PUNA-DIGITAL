from flask import Flask, render_template

app = Flask(__name__)

# Prototype V1: all displayed figures and records are fictitious demo data.
@app.route("/")
def public_home():
    return render_template("public.html")

@app.route("/gestion")
def dashboard():
    stats = [
        {"label": "Structures configurables", "value": "—", "note": "À importer depuis l’organigramme"},
        {"label": "Membres enregistrés", "value": "0", "note": "Aucune donnée réelle en démonstration"},
        {"label": "Activités planifiées", "value": "0", "note": "Espace prêt à être activé"},
        {"label": "Documents officiels", "value": "7", "note": "Documents attendus / à intégrer"},
    ]
    modules = [
        ("account-tree", "Structures", "Organisation nationale et provinciale", "structures"),
        ("users", "Membres", "Dossiers, statut et cartes de membre", "membres"),
        ("landmark", "Responsables", "Fonctions et mandats officiels", "responsables"),
        ("calendar-days", "Activités", "Réunions, événements et calendrier", "activites"),
        ("newspaper", "Actualités", "Communiqués et publications", "actualites"),
        ("folder-open", "Documents", "Statuts, règlements et archives", "documents"),
        ("wallet", "Finances", "Suivi administratif des recettes et dépenses", "finances"),
        ("shield-check", "Administration", "Comptes, rôles et journal d’audit", "administration"),
    ]
    return render_template("dashboard.html", stats=stats, modules=modules)

@app.route("/<section>")
def section(section):
    titles = {
        "structures": ("Structures", "Gestion des structures selon l’organigramme officiel."),
        "membres": ("Membres", "Espace préparé. Les champs et règles d’adhésion seront définis à partir des documents officiels."),
        "responsables": ("Responsables", "Les fonctions et mandats seront configurés après réception de l’organigramme."),
        "activites": ("Activités", "Calendrier et suivi des activités du parti."),
        "actualites": ("Actualités", "Publication et archivage des communications institutionnelles."),
        "documents": ("Documents", "Référentiel documentaire sécurisé du PUNA."),
        "finances": ("Finances", "Suivi administratif et financier avec accès strictement autorisé."),
        "administration": ("Administration", "Gestion des comptes, permissions et journaux d’audit."),
    }
    title, description = titles.get(section, ("Module", "Module en préparation."))
    return render_template("module.html", title=title, description=description, active=section)

if __name__ == "__main__":
    app.run(debug=True)
