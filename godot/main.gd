extends Node3D
# ALERTE 3D — client Godot 4.7. Reçoit les événements de la simulation par la passerelle (Kafka -> WebSocket)
# et envoie les commandes de l'observateur (alerte, rumeur, fermeture du pont, pause, relance).
# La scène ne décide rien : elle montre ce que la simulation publie, synchronisé sur l'horloge simulée.

const URL := "ws://127.0.0.1:8765"
const AgentView := preload("res://agent_view.gd")
const WorldBuilder := preload("res://world_builder.gd")
const KIND_COL := {"officiel": Color("4da3ff"), "rumeur": Color("ff4d5e"), "relais": Color("f5f5f5"), "observation": Color("ffd23f"),
	"correction": Color("3ddc84"), "message": Color("53d6ff"), "verification": Color("b48cff"), "famille": Color("ff9ecb")}
const KIND_FR := {"officiel": "bulletin officiel", "rumeur": "rumeur", "relais": "relais", "observation": "observation",
	"correction": "correction", "message": "message", "verification": "vérification", "famille": "famille"}
const CANAL_FR := {"face_a_face": "de vive voix", "telephone": "téléphone", "groupe": "groupe du quartier", "radio": "radio",
	"sirene": "sirène", "officiel": "alerte sur mobile"}
const SPEEDS := [1.0, 2.0, 5.0, 10.0, 20.0, 30.0, 60.0]   # ×1 = temps réel ; ×60 = 1 min simulée par seconde
const ADMIN_PAGE := "res://../admin/index.html"     # interface de gestion des villageois (page web, même passerelle)
const ACT_FR := {"rester": "reste", "preparer_depart": "prépare son départ", "partir": "part", "changer_itineraire": "change d'itinéraire",
	"relayer": "relaie", "verifier": "vérifie", "corriger": "corrige"}

var ws := WebSocketPeer.new()
var retry := 0.0
var world: Node3D
var agents := {}
var ainfo := {}
var journal := {}
var beliefs := {}
var last_think := {}
var cam := Camera3D.new()
var yaw := 0.55
var pitch := 0.72
var dist := 120.0
var cam_attr: CameraAttributesPractical
var focus := Vector3(-4, 0, 4)
var dragging := 0
var sel := ""
var follow := false
var follow_dist := 30.0              # distance de la caméra en vue suivie (F) ; la molette la change
var fpv := false                    # vue à la première personne de l'habitant sélectionné (touche V)
var fpv_look := Vector2.ZERO        # regard libre en vue subjective (clic droit + glisser) : écart de lacet, tangage
var fpv_hidden := ""                # habitant dont on masque le corps (la caméra est dans sa tête)
var fpv_was := false                # on sort de la vue subjective : la vue suivie reprend autour de l'habitant
var cam_mode := false               # mode de la caméra à l'image précédente (vue subjective ou non)
var cam_trans := 9.0                # secondes depuis le dernier changement de mode : transition douce au début
var fpv_panel: PanelContainer
var fpv_lbl := RichTextLabel.new()
var suivi := ""                     # --suivre=A04 : on suit un seul habitant, et on n'affiche que ce qu'il voit et sait
var why_panel: PanelContainer       # pourquoi cette décision et pas une autre (événement « explication », tools/suivi.py)
var why_lbl := RichTextLabel.new()
var why_fs := 13                    # taille du texte : réduite si l'explication dépasse l'écran
var why_attente := 0                # images à attendre (mise en page) avant de mesurer de nouveau
var why_sel := ""
var narr_lbl := Label.new()          # narrateur IA (événement « narration », sim/narrateur.py) : sous-titre façon film, en bas
var narr_son := AudioStreamPlayer.new()   # sa voix : WAV Piper reçu de la passerelle (message « narration.audio »)
var narr_fin := 0                   # heure (ms) où le sous-titre disparaît
var narr_attente := {}              # seq -> [texte, heure (ms) au-delà de laquelle, sans voix reçue, il passe sans voix]
var narr_file := []                 # [texte, voix] prêts : passent l'un après l'autre, jamais en même temps que la mairie
var narr_voix := true               # touche O : couper / remettre la voix du narrateur
var regard_t := 0.0                 # secondes passées par les yeux du même habitant (annonce du narrateur après 3 s)
var regard_dit := ""                # habitant déjà annoncé par le narrateur
var fiche_t := 0.0                  # secondes passées sur la fiche ouverte du même habitant (commentée par le narrateur après 4 s)
var fiche_sel := ""
var hud_ms := 0                     # prochaine réécriture des textes (5 fois par seconde : les refaire à chaque image coûtait très cher avec 100 fiches)
var hud_sel := ""
var fiches_dites := {}              # habitants dont le narrateur a déjà commenté la fiche (une fois par habitant et par run)
var badge := Label.new()            # « ● EN DIRECT ×4 » ou « ● REJEU ×4 » : run réel ou rejeu, et accélération, toujours visibles
var narr_sous_titre := false        # la narration est seulement dite, sans sous-titre (touche J : l'afficher aussi)
var mairie_son := AudioStreamPlayer.new()  # sirène de la mairie à chaque bulletin (le narrateur attend qu'elle se taise)
var sirene: AudioStreamWAV
var pluie_son := AudioStreamPlayer.new()   # fond sonore de la crue : pluie et eau, plus fort quand l'eau monte                   # vue générale expliquée : habitant choisi par l'explication (sa fiche reste fermée)
var crue_rate := 0.0
var network_up := true
var cine := false
var cine_v := 0.08                   # vitesse de rotation de la vue Ciné (radians par seconde)
var dist_v := 0.0                    # film : rapprochement (< 0) ou recul (> 0) continu de la caméra, en unités par seconde
var plan := []                       # film : plan de caméra (--plan=fichier.json), appliqué selon l'heure du film
var show_cells := true
var t_sim := 540.0
var t_end := 600.0
var level := -1.35
var level_shown := -1.35
var storm := 0.0
var started := false
var run_info := {}
var truth := {"bridge": "ouvert", "danger": false, "refuges": []}
var ind := {}
var metrics := {}
var hist := []
var pulses := []
var waves := []
var bulletin_t := 0.0
var replay := false
var run_id := ""                                    # identifiant du run affiché (enveloppe de run.start) : bouton Résultats
var resultats_pid := {}                             # run_id -> processus tools/resultats.py --suivre déjà lancé
var paused := false
var tick_dt := 1.0
var last_tick_ms := 0
var film_ms := 0.0      # horloge du film (--film=1) : temps des images, pas celui du PC
var refuge_names := {}
var rain: CPUParticles3D
var rain_mat: StandardMaterial3D
var env: Environment
var sun: DirectionalLight3D
var sky_mat: ProceduralSkyMaterial
var ring: MeshInstance3D
# interface
var ui := CanvasLayer.new()         # vue par défaut : uniquement des repères visuels, aucun texte (consigne du cours)
var txt := CanvasLayer.new()        # panneaux de texte À CÔTÉ de la scène, comme dans la vidéo AGORA (touche I : masquer)
var vis := Control.new()
var show_text := true               # panneaux latéraux ; la scène 3D elle-même reste toujours sans texte
var left_panel: PanelContainer
var right_panel: PanelContainer
var haut_droit: Array = []          # indicateurs et courbes : cachés pendant une explication, le menu reste en bas
var feed_panel: PanelContainer
var title_panel: PanelContainer
var title_lbl := RichTextLabel.new()
var feed_lbl := RichTextLabel.new()
var cards_box := VBoxContainer.new()
var cards := {}
var feed := []
var clock_lbl := Label.new()
var status_lbl := Label.new()
var banner := RichTextLabel.new()
var banner_panel: PanelContainer
var ind_lbl := RichTextLabel.new()
var insp := RichTextLabel.new()
var insp_panel: PanelContainer
var chart := Control.new()
var lines := {}
var help_lbl := Label.new()
var waiting := Label.new()
var btns := {}
var shot := {}          # capture d'écran automatique : godot --path . -- --shot=img.png --after=20 [--select=A04 [--fpv=1]] [--cam=x,y,z,dist,yaw,pitch]

## Au lancement : ciel et lumière, construction du monde, caméra, interface, puis connexion à la passerelle (ou au rejeu) par WebSocket.
func _ready() -> void:
	_environment()
	world = WorldBuilder.new()
	add_child(world)
	cam.fov = 38.0                      # focale longue : vue de maquette (vidéo AGORA)
	cam.far = 1600.0
	cam_attr = CameraAttributesPractical.new()     # flou « tilt-shift » optionnel (touche P), coupé par défaut : image nette
	cam_attr.dof_blur_far_enabled = false
	cam_attr.dof_blur_near_enabled = false
	cam_attr.dof_blur_amount = 0.09
	cam.attributes = cam_attr
	add_child(cam)
	var tm := TorusMesh.new()
	tm.inner_radius = 0.52
	tm.outer_radius = 0.6        # anneau de sélection : 1,20 m, épaisseur 0,08 m
	ring = MeshInstance3D.new()
	ring.mesh = tm
	var rm := StandardMaterial3D.new()
	rm.shading_mode = BaseMaterial3D.SHADING_MODE_UNSHADED
	rm.albedo_color = Color("ffe08a")
	ring.material_override = rm
	ring.visible = false
	add_child(ring)
	_ui()
	ws.inbound_buffer_size = 16 * 1024 * 1024
	ws.connect_to_url(URL)
	for arg in OS.get_cmdline_user_args():
		var kv := arg.trim_prefix("--").split("=")
		if kv.size() == 2:
			shot[kv[0]] = kv[1]
	if shot.has("plan"):                             # film : [{"t": s, "focus": [x, z], "dist", "yaw", "pitch", "cine", "rot", "dist_v", "select", "follow", "follow_dist", "fpv", "texte"}]
		var lu = JSON.parse_string(FileAccess.get_file_as_string(shot["plan"]))
		if lu is Array:
			plan = lu
			plan.sort_custom(func(a, b): return float(a["t"]) < float(b["t"]))
	if shot.has("suivre"):
		suivi = shot["suivre"]
		show_cells = false                           # la grille de l'eau est une information de l'observateur
	if shot.has("cam"):
		var c: PackedStringArray = str(shot["cam"]).split(",")
		focus = Vector3(float(c[0]), float(c[1]), float(c[2]))
		dist = float(c[3])
		yaw = float(c[4])
		pitch = float(c[5])

const SKY_TOP := Color("6d6aa8")
const SKY_HOR := Color("f0a77c")
## Ciel, brouillard, lumière du soleil et ombres de la scène.
func _environment() -> void:
	sky_mat = ProceduralSkyMaterial.new()
	sky_mat.sky_top_color = SKY_TOP                 # ciel de fin de journée, rose et violet, comme dans la vidéo
	sky_mat.sky_horizon_color = SKY_HOR
	sky_mat.ground_horizon_color = SKY_HOR
	sky_mat.ground_bottom_color = Color("4a3550")
	sky_mat.sun_angle_max = 20.0
	var sky := Sky.new()
	sky.sky_material = sky_mat
	env = Environment.new()
	env.background_mode = Environment.BG_SKY
	env.sky = sky
	env.ambient_light_source = Environment.AMBIENT_SOURCE_SKY
	env.ambient_light_energy = 0.9
	env.ambient_light_sky_contribution = 0.55        # le ciel rose ne teinte pas tout : l'herbe reste verte
	env.ambient_light_color = Color("c8ccd8")
	env.tonemap_mode = Environment.TONE_MAPPER_FILMIC
	env.tonemap_exposure = 1.05
	env.ssao_enabled = true
	env.ssao_radius = 1.4
	env.glow_enabled = true
	env.glow_intensity = 0.35
	env.glow_bloom = 0.0
	env.glow_hdr_threshold = 1.2
	env.fog_enabled = true
	env.fog_light_color = Color("c9a6b4")
	env.fog_density = 0.0015
	env.fog_aerial_perspective = 0.0
	env.fog_sky_affect = 0.2
	env.adjustment_enabled = true
	env.adjustment_saturation = 1.12
	env.adjustment_contrast = 1.15
	var we := WorldEnvironment.new()
	we.environment = env
	add_child(we)
	sun = DirectionalLight3D.new()
	sun.rotation_degrees = Vector3(-32, -35, 0)      # soleil bas et chaud : lumière dorée, longues ombres
	sun.light_energy = 1.35
	sun.light_color = Color("ffd6a8")
	sun.shadow_enabled = true
	sun.directional_shadow_max_distance = 260.0
	add_child(sun)
	rain = CPUParticles3D.new()                     # pluie qui suit la caméra, plus dense quand la crue monte
	rain.amount = 3500
	rain.lifetime = 1.1
	rain.preprocess = 1.0
	rain.emission_shape = CPUParticles3D.EMISSION_SHAPE_BOX
	rain.emission_box_extents = Vector3(60, 2, 60)
	rain.direction = Vector3(0.15, -1, 0.05)
	rain.spread = 2.0
	rain.gravity = Vector3(0, -30, 0)
	rain.initial_velocity_min = 22.0
	rain.initial_velocity_max = 28.0
	var dm := BoxMesh.new()
	dm.size = Vector3(0.02, 0.5, 0.02)
	rain.mesh = dm
	var rmat := StandardMaterial3D.new()
	rmat.albedo_color = Color(0.75, 0.8, 0.88, 0.35)
	rmat.transparency = BaseMaterial3D.TRANSPARENCY_ALPHA
	rmat.shading_mode = BaseMaterial3D.SHADING_MODE_UNSHADED
	rain.material_override = rmat
	rain_mat = rmat
	rain.local_coords = false
	rain.cast_shadow = GeometryInstance3D.SHADOW_CASTING_SETTING_OFF
	add_child(rain)

# ---------- interface ----------
## Crée un panneau d'interface semi-transparent aux coins arrondis.
func _panel(pos: Vector2, size: Vector2, alpha := 0.78) -> PanelContainer:
	var p := PanelContainer.new()
	var sb := StyleBoxFlat.new()
	sb.bg_color = Color(0.06, 0.08, 0.11, alpha)
	sb.set_corner_radius_all(10)
	sb.set_content_margin_all(12)
	sb.border_color = Color(1, 1, 1, 0.08)
	sb.set_border_width_all(1)
	p.add_theme_stylebox_override("panel", sb)
	p.position = pos
	p.size = size
	txt.add_child(p)
	return p

## Règle un texte riche (BBCode) : taille de police, hauteur ajustée au contenu, sans barre de défilement.
func _rt(r: RichTextLabel, fs := 15) -> void:
	r.bbcode_enabled = true
	r.fit_content = true
	r.scroll_active = false
	r.add_theme_font_size_override("normal_font_size", fs)
	r.add_theme_font_size_override("bold_font_size", fs)
	r.add_theme_font_size_override("italics_font_size", fs)
	r.mouse_filter = Control.MOUSE_FILTER_IGNORE

## Change la taille du texte du panneau « pourquoi » (explications du rejeu) pour qu'il tienne à l'écran.
func _why_taille(fs: int) -> void:
	why_fs = fs
	why_attente = 3
	for n in ["normal_font_size", "bold_font_size", "italics_font_size"]:
		why_lbl.add_theme_font_size_override(n, fs)
	why_panel.size.y = 0

## Construit toute l'interface : panneaux d'indicateurs, journal, graphiques, fiches des habitants, boutons de commande.
func _ui() -> void:
	add_child(ui)
	add_child(txt)
	txt.visible = show_text
	vis.set_anchors_preset(Control.PRESET_FULL_RECT)
	vis.mouse_filter = Control.MOUSE_FILTER_IGNORE
	vis.draw.connect(_draw_vis)
	ui.add_child(vis)
	# colonne de gauche : une fiche par habitant (identifiant, couleur de casquette, état, risque, croyances)
	left_panel = _panel(Vector2(12, 14), Vector2(300, 860), 0.82)
	var lv := VBoxContainer.new()
	lv.add_theme_constant_override("separation", 4)
	left_panel.add_child(lv)
	clock_lbl.add_theme_font_size_override("font_size", 20)
	clock_lbl.text = "ALERTE · Rive-Claire"
	lv.add_child(clock_lbl)
	status_lbl.add_theme_font_size_override("font_size", 11)
	status_lbl.modulate = Color(1, 1, 1, 0.7)
	status_lbl.autowrap_mode = TextServer.AUTOWRAP_WORD_SMART
	status_lbl.custom_minimum_size = Vector2(276, 0)
	lv.add_child(status_lbl)
	var sc := ScrollContainer.new()
	sc.custom_minimum_size = Vector2(276, 0)
	sc.size_flags_vertical = Control.SIZE_EXPAND_FILL
	sc.horizontal_scroll_mode = ScrollContainer.SCROLL_MODE_DISABLED
	lv.add_child(sc)
	cards_box.add_theme_constant_override("separation", 5)
	cards_box.custom_minimum_size = Vector2(270, 0)
	sc.add_child(cards_box)
	# titre en haut au centre : la scène en cours et le décompte
	title_panel = _panel(Vector2(560, 14), Vector2(480, 0), 0.7)
	_rt(title_lbl, 14)
	title_lbl.custom_minimum_size = Vector2(456, 0)
	title_lbl.horizontal_alignment = HORIZONTAL_ALIGNMENT_CENTER
	title_panel.add_child(title_lbl)
	# fil en direct en bas : les derniers messages échangés, mot pour mot
	feed_panel = _panel(Vector2(324, 760), Vector2(620, 0), 0.8)
	_rt(feed_lbl, 12)
	feed_lbl.custom_minimum_size = Vector2(596, 0)
	feed_panel.add_child(feed_lbl)
	banner.visible = false
	# colonne de droite : indicateurs, courbes, commandes
	right_panel = _panel(Vector2(1248, 14), Vector2(340, 0), 0.82)
	var rv := VBoxContainer.new()
	rv.add_theme_constant_override("separation", 6)
	right_panel.add_child(rv)
	_rt(ind_lbl, 12)
	ind_lbl.custom_minimum_size = Vector2(316, 0)
	ind_lbl.text = "[b]Indicateurs[/b]\n[color=#8899aa]En attente des indicateurs calculés par la passerelle…[/color]"
	rv.add_child(ind_lbl)
	chart.custom_minimum_size = Vector2(316, 100)
	chart.mouse_filter = Control.MOUSE_FILTER_IGNORE
	chart.draw.connect(_draw_chart)
	rv.add_child(chart)
	var leg := Label.new()
	leg.add_theme_font_size_override("font_size", 11)
	leg.text = "— contexte commun   — convergence refuge   — au refuge"
	leg.modulate = Color(1, 1, 1, 0.6)
	rv.add_child(leg)
	var head := Label.new()
	head.add_theme_font_size_override("font_size", 11)
	head.text = "SCÉNARIOS ET COMMANDES"
	head.modulate = Color(1, 1, 1, 0.55)
	rv.add_child(head)
	var grid := GridContainer.new()
	grid.columns = 2
	grid.add_theme_constant_override("h_separation", 6)
	grid.add_theme_constant_override("v_separation", 6)
	rv.add_child(grid)
	for b in [["alert", "Alerte officielle (A)", "4da3ff"], ["rumor", "Rumeur (U)", "ff4d5e"], ["bridge", "Fermer le pont (B)", "ff9f1c"], ["pause", "Pause (Espace)", "f4f1e8"],
			["mode", "Sync/Async (M)", "b48cff"], ["scen", "Scénario (N)", "53d6ff"], ["restart", "Relancer (R)", "3ddc84"], ["cells", "Cellules (G)", "ffd23f"],
			["cine", "Ciné (C)", "f4f1e8"], ["follow", "Suivre (F)", "f4f1e8"], ["fpv", "1re personne (V)", "ff9ecb"], ["network", "Couper le réseau (K)", "ff9f1c"],
			["admin", "Villageois (H)", "3ddc84"], ["faster", "Accélérer (+)", "53d6ff"], ["slower", "Ralentir (−)", "53d6ff"], ["resultats", "Résultats (L)", "ffd23f"], ["comparer", "Comparer les runs (Y)", "ffd23f"]]:
		var bt := Button.new()
		bt.text = "●  " + b[1]
		bt.alignment = HORIZONTAL_ALIGNMENT_LEFT
		bt.focus_mode = Control.FOCUS_NONE
		bt.custom_minimum_size = Vector2(155, 30)
		bt.add_theme_font_size_override("font_size", 12)
		bt.add_theme_color_override("font_color", Color(b[2]).lerp(Color.WHITE, 0.35))
		var sb := StyleBoxFlat.new()
		sb.bg_color = Color(1, 1, 1, 0.06)
		sb.set_corner_radius_all(6)
		sb.set_content_margin_all(6)
		bt.add_theme_stylebox_override("normal", sb)
		var sh := sb.duplicate()
		sh.bg_color = Color(1, 1, 1, 0.14)
		bt.add_theme_stylebox_override("hover", sh)
		bt.add_theme_stylebox_override("pressed", sh)
		bt.pressed.connect(_on_button.bind(b[0]))
		grid.add_child(bt)
		btns[b[0]] = bt
	help_lbl.add_theme_font_size_override("font_size", 11)
	help_lbl.modulate = Color(1, 1, 1, 0.5)
	help_lbl.autowrap_mode = TextServer.AUTOWRAP_WORD_SMART
	help_lbl.custom_minimum_size = Vector2(316, 0)
	help_lbl.text = "Clic sur un habitant ou sa fiche : sa mémoire · clic droit + glisser : tourner · molette : zoom · ZQSD/WASD : déplacer · T : vue du dessus · Tab : habitant suivant · V : voir par ses yeux · + / − : accélérer, ralentir · H : gérer les villageois · L : résultats du run · P : flou miniature · I : masquer les panneaux · O : voix du narrateur · J : sous-titre du narrateur"
	rv.add_child(help_lbl)
	haut_droit = [ind_lbl, chart, leg]
	if "--film=1" in OS.get_cmdline_user_args():
		get_viewport().gui_disable_input = true       # film : le menu est visible, mais aucun clic n'est pris en compte
	# fiche détaillée de l'habitant sélectionné, à droite de la colonne des habitants
	insp_panel = _panel(Vector2(324, 70), Vector2(400, 0), 0.86)
	_rt(insp, 12)
	insp.custom_minimum_size = Vector2(376, 0)
	insp_panel.add_child(insp)
	# vue subjective : ce que l'habitant sait et voit, en bas au centre (remplace la fiche détaillée)
	fpv_panel = _panel(Vector2(560, 600), Vector2(520, 0), 0.72)
	_rt(fpv_lbl, 13)
	fpv_lbl.custom_minimum_size = Vector2(496, 0)
	fpv_panel.add_child(fpv_lbl)
	fpv_panel.visible = false
	why_panel = _panel(Vector2(1010, 14), Vector2(576, 0), 0.88)
	_rt(why_lbl, 13)
	why_lbl.custom_minimum_size = Vector2(552, 0)
	why_panel.add_child(why_lbl)
	why_panel.visible = false
	var couche := CanvasLayer.new()                  # sa propre couche : reste visible quand on masque les panneaux (I)
	couche.layer = 5
	add_child(couche)
	narr_lbl.add_theme_font_size_override("font_size", 25)
	narr_lbl.add_theme_color_override("font_color", Color(1, 1, 1))
	narr_lbl.add_theme_color_override("font_outline_color", Color(0, 0, 0, 0.9))
	narr_lbl.add_theme_constant_override("outline_size", 9)
	narr_lbl.add_theme_color_override("font_shadow_color", Color(0, 0, 0, 0.6))
	narr_lbl.add_theme_constant_override("shadow_offset_y", 3)
	narr_lbl.horizontal_alignment = HORIZONTAL_ALIGNMENT_CENTER
	narr_lbl.autowrap_mode = TextServer.AUTOWRAP_WORD_SMART
	narr_lbl.custom_minimum_size = Vector2(820, 0)
	narr_lbl.mouse_filter = Control.MOUSE_FILTER_IGNORE
	narr_lbl.visible = false
	couche.add_child(narr_lbl)
	badge.add_theme_font_size_override("font_size", 22)
	badge.add_theme_color_override("font_color", Color(1, 1, 1))
	var bst := StyleBoxFlat.new()
	bst.set_corner_radius_all(8)
	bst.content_margin_left = 14
	bst.content_margin_right = 14
	bst.content_margin_top = 4
	bst.content_margin_bottom = 4
	badge.add_theme_stylebox_override("normal", bst)
	badge.mouse_filter = Control.MOUSE_FILTER_IGNORE
	badge.visible = false
	couche.add_child(badge)
	add_child(narr_son)
	add_child(mairie_son)
	sirene = _sirene()
	pluie_son.stream = _pluie()
	pluie_son.volume_db = -40.0
	add_child(pluie_son)
	waiting.text = "En attente de la simulation…\nLancez « docker compose up » puis patientez (téléchargement des modèles au premier lancement)."
	waiting.add_theme_font_size_override("font_size", 20)
	waiting.horizontal_alignment = HORIZONTAL_ALIGNMENT_CENTER
	waiting.position = Vector2(400, 470)
	waiting.size = Vector2(800, 100)
	txt.add_child(waiting)

## Ajoute la fiche cliquable d'un habitant de la fiche (nom, situation, couleur) qui le sélectionne.
func _card(info: Dictionary, col: Color) -> void:
	var bt := Button.new()                           # fiche cliquable : sélectionne l'habitant
	bt.focus_mode = Control.FOCUS_NONE
	bt.custom_minimum_size = Vector2(270, 54)
	var sb := StyleBoxFlat.new()
	sb.bg_color = Color(1, 1, 1, 0.05)
	sb.set_corner_radius_all(6)
	sb.border_color = col
	sb.border_width_left = 4
	bt.add_theme_stylebox_override("normal", sb)
	bt.add_theme_stylebox_override("hover", sb)
	bt.add_theme_stylebox_override("pressed", sb)
	var r := RichTextLabel.new()
	_rt(r, 11)
	r.position = Vector2(10, 4)
	r.size = Vector2(256, 48)
	r.fit_content = false
	bt.add_child(r)
	bt.pressed.connect(func(): sel = info["id"])
	cards_box.add_child(bt)
	cards[info["id"]] = [bt, r, sb]

## Bouton Résultats (L) : fabrique la page des résultats DU RUN AFFICHÉ (tools/resultats.py, en arrière-plan) et l'ouvre dans le navigateur.
## Tant que le run tourne, le script refait la page toutes les 10 s et la page se recharge toute seule ; il s'arrête à la fin du run.
func _ouvrir_resultats() -> void:
	if run_id == "":
		_banner("Résultats : aucun run reçu pour l'instant")
		return
	var racine := ProjectSettings.globalize_path("res://..").simplify_path()
	var page := racine + "/data/resultats/" + run_id + ".html"
	var id := run_id
	var t0 := int(Time.get_unix_time_from_system())
	if not (resultats_pid.has(id) and OS.is_process_running(resultats_pid[id])):
		var args := PackedStringArray([racine + "/tools/resultats.py", id, "--suivre"])
		var pid := OS.create_process("python", args)
		if pid <= 0:
			pid = OS.create_process("py", args)            # lanceur Python de Windows, si « python » n'est pas dans le PATH
		if pid <= 0:
			_banner("[color=#ff4d5e]Résultats : Python introuvable[/color] (lancer à la main : python tools/resultats.py %s)" % id)
			return
		resultats_pid[id] = pid
	_banner("Résultats du run %s : la page s'ouvre dans le navigateur…" % id)
	for _i in 40:                                      # attend que la page soit (re)faite, sans bloquer l'affichage (20 s au plus)
		if FileAccess.file_exists(page) and FileAccess.get_modified_time(page) >= t0 - 1:
			break
		if FileAccess.file_exists(page) and resultats_pid.has(id) and not OS.is_process_running(resultats_pid[id]):
			break                                          # run fini déjà traité : la page existante est à jour
		await get_tree().create_timer(0.5).timeout
	if FileAccess.file_exists(page):
		OS.shell_open(page)
	else:
		_banner("[color=#ff4d5e]Résultats : la page n'a pas pu être faite[/color] (python tools/resultats.py %s)" % id)

## Bouton Comparer les runs (Y) : refait la page de comparaison de tous les runs enregistrés (tools/comparer.py), avec le run affiché
## coché d'office, et l'ouvre dans le navigateur. On y coche les autres runs (hier, aujourd'hui…) pour les voir côte à côte.
func _ouvrir_comparaison() -> void:
	var racine := ProjectSettings.globalize_path("res://..").simplify_path()
	var page := racine + "/data/resultats/comparaison.html"
	var t0 := int(Time.get_unix_time_from_system())
	var args := PackedStringArray([racine + "/tools/comparer.py"] + (["--courant", run_id] if run_id != "" else []))
	var pid := OS.create_process("python", args)
	if pid <= 0:
		pid = OS.create_process("py", args)                # lanceur Python de Windows, si « python » n'est pas dans le PATH
	if pid <= 0:
		_banner("[color=#ff4d5e]Comparaison : Python introuvable[/color] (lancer à la main : python tools/comparer.py)")
		return
	_banner("Comparaison des runs : la page s'ouvre dans le navigateur…")
	for _i in 60:                                      # attend que la page soit refaite, sans bloquer l'affichage (30 s au plus)
		if FileAccess.file_exists(page) and FileAccess.get_modified_time(page) >= t0 - 1:
			break
		if not OS.is_process_running(pid):
			break
		await get_tree().create_timer(0.5).timeout
	if FileAccess.file_exists(page):
		OS.shell_open(page)
	else:
		_banner("[color=#ff4d5e]Comparaison : la page n'a pas pu être faite[/color] (python tools/comparer.py)")

## Action d'un bouton ou d'une touche : envoie la commande à la simulation (alerte, rumeur, pont, réseau, pause, vitesse, relance…) ou ouvre la page des villageois.
func _on_button(id: String) -> void:
	match id:
		"alert": _send({"type": "inject_alert"})
		"rumor": _send({"type": "inject_rumor"})
		"bridge": _send({"type": "close_bridge"})
		"pause": _send({"type": "resume" if paused else "pause"})
		"mode": _send({"type": "set_mode", "mode": "sync" if run_info.get("mode", "async") == "async" else "async"})
		"scen": _send({"type": "set_scenario", "scenario": "pont_ouvert" if run_info.get("scenario", "") == "pont_ferme" else "pont_ferme"})
		"restart": _send({"type": "restart"})
		"cells":
			show_cells = not show_cells
			if world.cells:
				world.cells.visible = show_cells
			_banner(("[color=#ffd23f]Cellules de crue affichées[/color] : carrés de 5 m colorés selon la hauteur d'eau (jaune peu, rouge beaucoup)%s" % ("" if level > 0.0 else " — rien à voir tant que l'eau n'a pas débordé de la rivière")) if show_cells else "Cellules de crue cachées (G pour les remontrer)")
		"cine": cine = not cine
		"follow": follow = not follow
		"fpv":
			fpv = not fpv
			fpv_look = Vector2.ZERO
			if fpv and (sel == "" or not agents.has(sel)) and not agents.is_empty():
				var ids := agents.keys()
				ids.sort()
				sel = ids[0]
		"network": _send({"type": "network_down"})
		"faster", "slower":                              # vitesse du temps simulé, en cours de run
			var cur_s: float = float(run_info.get("time_scale", 1.0))
			var i := 0
			while i < SPEEDS.size() - 1 and SPEEDS[i] < cur_s - 0.01:
				i += 1
			i = clamp(i + (1 if id == "faster" else -1), 0, SPEEDS.size() - 1)
			_send({"type": "set_speed", "scale": SPEEDS[i]})
		"admin": OS.shell_open(ProjectSettings.globalize_path(ADMIN_PAGE).simplify_path())
		"resultats": _ouvrir_resultats()
		"comparer": _ouvrir_comparaison()
		"text":
			show_text = not show_text
			txt.visible = show_text

## Envoie une commande JSON à la simulation par le WebSocket, si la connexion est ouverte.
func _send(d: Dictionary) -> void:
	if ws.get_ready_state() == WebSocketPeer.STATE_OPEN:
		ws.send_text(JSON.stringify(d))
		_banner("[color=#9fb0c0]Commande envoyée : %s[/color]" % d["type"])

## Affiche un message en haut de l'écran et le garde dans le fil des derniers événements.
func _banner(t: String) -> void:
	banner.text = t
	feed.append("[color=#8899aa]%s[/color]  %s" % [_hm(t_sim), t])
	if feed.size() > 4:
		feed.pop_front()
	feed_lbl.text = "[color=#8899aa]FIL EN DIRECT[/color]\n" + "\n".join(feed)

## Minutes depuis minuit → « 09:20 ».
func _hm(t: float) -> String:
	t = max(0.0, t)
	return "%02d:%02d" % [int(t / 60.0), int(fmod(t, 60.0))]

## Nom lisible d'un habitant ou d'une source (mairie, anonyme) à partir de son identifiant.
func _name(id) -> String:
	if id == null:
		return "?"
	if str(id) == "mairie":
		return "la mairie"
	if str(id) == "anonyme":
		return "un anonyme"
	return "%s (%s)" % [ainfo.get(str(id), {}).get("name", str(id)), str(id)]

# ---------- réseau ----------
## À chaque image : lit les messages du WebSocket, anime la scène, la caméra et l'interface ; en mode film, signale chaque image au rejeu.
func _process(delta: float) -> void:
	_regard(delta)
	_fiche(delta)
	ws.poll()
	var st := ws.get_ready_state()
	if st == WebSocketPeer.STATE_OPEN:
		if shot.has("film"):                         # film (tools/rejouer_3d.py --film) : chaque image fait avancer le rejeu
			film_ms += delta * 1000.0
			ws.send_text('{"type":"image"}')
			_appliquer_plan()
		var n := 0
		while ws.get_available_packet_count() > 0 and n < 400:
			_handle(ws.get_packet().get_string_from_utf8())
			n += 1
	elif st == WebSocketPeer.STATE_CLOSED:
		retry -= delta
		if retry <= 0:
			retry = 2.0
			ws = WebSocketPeer.new()
			ws.inbound_buffer_size = 16 * 1024 * 1024
			ws.connect_to_url(URL)
	waiting.visible = not started
	if shot.has("shot") and Time.get_ticks_msec() > float(shot.get("after", "20")) * 1000.0:
		get_viewport().get_texture().get_image().save_png(shot["shot"])
		print("capture : ", shot["shot"], " t_sim=", _hm(t_sim), " agents=", agents.size())
		get_tree().quit()
		shot.erase("shot")
	if shot.has("select") and agents.has(shot["select"]):
		sel = shot["select"]
		fpv = shot.has("fpv")
	if suivi != "" and agents.has(suivi):
		sel = suivi                                  # Tab, clic ou Échap ne changent pas l'habitant suivi (V : voir la scène de l'extérieur)
	_animate(delta)
	_camera(delta)
	_hud()

## Vue par les yeux d'un habitant gardée 3 s (la caméra a fini de glisser jusqu'à sa tête) : demande au narrateur de l'annoncer (commande « regard »), une fois par habitant.
func _regard(delta: float) -> void:
	if not fpv or sel == "":
		regard_t = 0.0
		regard_dit = ""
		return
	if sel == regard_dit:
		return
	regard_t += delta
	if regard_t > 3.0 and ws.get_ready_state() == WebSocketPeer.STATE_OPEN:
		ws.send_text(JSON.stringify({"type": "regard", "agent": sel}))
		regard_dit = sel
		regard_t = 0.0

## Fiche d'un habitant gardée ouverte 4 s : demande au narrateur de la commenter (commande « fiche » : sa mémoire, sa justification), une fois par habitant.
func _fiche(delta: float) -> void:
	if fpv or sel == "" or not insp_panel.visible or sel != fiche_sel:
		fiche_t = 0.0
		fiche_sel = sel
		return
	if fiches_dites.has(sel):
		return
	fiche_t += delta
	if fiche_t > 4.0 and not replay and ws.get_ready_state() == WebSocketPeer.STATE_OPEN:
		ws.send_text(JSON.stringify({"type": "fiche", "agent": sel}))
		fiches_dites[sel] = true

## Traite un événement reçu de la simulation selon son type (départ, arrivée, message, croyance, eau, indicateurs, pont, rumeur…) et met à jour la scène et les panneaux.
func _handle(txt: String) -> void:
	var ev = JSON.parse_string(txt)
	if typeof(ev) != TYPE_DICTIONARY:
		return
	var ty: String = ev.get("type", "")
	var d: Dictionary = ev.get("data", {})
	var a = ev.get("agent")
	if ev.get("t_sim", -1) is float and ev["t_sim"] >= 0 and ty != "indicator":
		t_sim = max(t_sim, ev["t_sim"])
	replay = ev.get("replay", replay)
	match ty:
		"run.start":
			run_id = str(ev.get("run_id", ""))
			_start(d)
		"world.tick":
			var now := int(film_ms) if shot.has("film") else Time.get_ticks_msec()
			if last_tick_ms > 0:
				tick_dt = clamp((now - last_tick_ms) / 1000.0, 0.15, 3.0)
			last_tick_ms = now
			level = d["level"]
			world.set_bridge(d.get("bridge", true))
			for p in d["agents"]:
				var v = agents.get(p["id"])
				if v == null:
					continue
				var po: Vector2 = world.push_out(Vector2(p["x"], p["z"]))   # jamais affiché dans un mur
				var tgt := Vector3(po.x, 0, po.y)
				var old: Vector3 = v.target
				if p["state"] == "sheltered" and not p.get("distress", false):   # à l'abri : il entre dans la maison la plus proche, pas d'un coup dans la rue
					if v.abri == null:
						var dr = world.nearest_door(v.position.x, v.position.z)
						v.abri = Vector3(dr.x, 0, dr.y) if dr != null else tgt
						var dv: Vector3 = v.abri - v.position
						v.vel = dv.normalized() * max(v.vel.length(), 1.4) if dv.length() > 0.05 else Vector3.ZERO
					v.target = v.abri
				else:
					v.abri = null
					v.target = tgt
					v.vel = (tgt - old) / tick_dt
				v.depth = p.get("depth", 0.0)
				v.thinking = p.get("thinking", false)
				v.distress = p.get("distress", false)
				v.set_state(p["state"])
		"flood.update":
			level = d["level"]
			crue_rate = float(d.get("rate", 0.0))
			world.set_cells(d["cells"], d["level"])
		"network.down":
			network_up = false
			_banner("[color=#ff9f1c][b]Réseau mobile coupé[/b][/color] : plus de téléphone ni de groupe du quartier. Restent la voix, la radio et la sirène.")
		"message.lost":
			_log(a, "[color=#ff9f1c]n'arrive pas à joindre[/color] %s (%s)" % [", ".join(d["to"]), d["reason"]])
		"world.truth": truth = d
		"bridge.closed":
			world.set_bridge(false)
			_banner("[color=#ff6b6b][b]Le Pont Central est fermé[/b][/color] (vérité du monde). Les habitants ne le sauront qu'en le voyant ou en l'apprenant.")
		"official.bulletin":
			bulletin_t = 4.0
			if narr_voix:
				mairie_son.stream = sirene
				mairie_son.play()
			waves.append({"pos": world.poste_pos + Vector3(0, 2, 0), "t": 0.0, "col": KIND_COL["officiel"]})
			_banner("[color=#4da3ff][b]Mairie → tous[/b][/color]  « %s »" % d["text"])
			var via: Dictionary = d.get("canaux", {})
			for id in d.get("to", []):
				_log(id, "[color=#4da3ff]bulletin[/color] de la mairie (%s, %s)" % [d["level"], CANAL_FR.get(via.get(id, ""), "?")])
			for id in d.get("missed", []):
				_log(id, "[color=#ff9f1c]n'a pas reçu[/color] le bulletin de la mairie (%s)" % d["level"])
		"rumor":
			for id in d["targets"]:
				if agents.has(id):
					waves.append({"pos": agents[id].position + Vector3(0, 2, 0), "t": 0.0, "col": KIND_COL["rumeur"]})
					_log(id, "[color=#ff4d5e]anonyme[/color] : « %s »" % d["text"])
			_banner("[color=#ff4d5e][b]Rumeur anonyme → %s[/b][/color]  « %s »  [color=#9fb0c0](%s)[/color]" % [", ".join(d["targets"]), d["text"], "vraie" if d.get("true", false) else "fausse"])
		"agent.say": _say(str(a), d)
		"agent.think":
			last_think[a] = d
			_log(a, "[color=#c9a8ff]décide[/color] %s : %s%s" % [ACT_FR.get(d["action"], d["action"]), d["why"], ("  [%s]" % d.get("model", "")) if d.get("decider", "rule") != "rule" else ""])
		"agent.belief": beliefs[a] = d
		"agent.prepare": _log(a, "[color=#f2b134]prépare[/color] son départ (prêt à %s)" % _hm(d["ready_at"]))
		"agent.depart":
			_log(a, "[color=#f2b134]part[/color] vers %s par %s" % [refuge_names.get(d["refuge"], d["refuge"]), str(d["via"]).replace("_", " ")])
		"agent.reroute":
			_log(a, "[color=#ff9f1c]demi-tour[/color] (%s) → %s" % [d["reason"], refuge_names.get(d.get("refuge", ""), "?")])
		"agent.blocked": _log(a, "[color=#ff4d5e]bloqué[/color] : %s" % d["reason"])
		"agent.shelter": _log(a, "[color=#9b8cff]à l'abri hors refuge[/color] : %s" % d["reason"])
		"agent.distress": _log(a, "[color=#ff4d5e][b]en danger[/b][/color] : %s" % d["reason"])
		"agent.distress_end": _log(a, "[color=#3ddc84]n'est plus en danger[/color]")
		"agent.victim":
			_log(a, "[color=#c8323a][b]victime[/b][/color] : %s" % d["reason"])
			_banner("[color=#c8323a][b]Victime : %s[/b][/color]  %s, en danger depuis %d min" % [_name(a), d["reason"], int(d.get("minutes", 0))])
		"house.damage": world.set_damage(d["agents"], d["level"])
		"agent.arrive":
			_log(a, "[color=#3ddc84]au refuge[/color] : %s" % refuge_names.get(d["refuge"], d["refuge"]))
			if d.has("load") and d.has("cap"):
				world.set_refuge(d["refuge"], int(d["load"]), int(d["cap"]), refuge_names.get(d["refuge"], d["refuge"]))
		"agent.observe":
			var w: String = d["what"]
			_log(a, "[color=#ffd23f]voit[/color] %s" % ({"eau": "de l'eau (%d cm)" % int(d.get("depth", 0) * 100), "pont_ferme": "le pont fermé", "rue_inondee": "la rue inondée (%s)" % d.get("street", "")}.get(w, w)))
		"agent.verify": _log(a, "[color=#b48cff]vérifie[/color] appelle le poste municipal")
		"agent.verify_result": _log(a, "[color=#b48cff]réponse[/color] %s" % d["result"])
		"refuge.full": _log(a, "[color=#ff4d5e]refuge plein[/color] : %s" % refuge_names.get(d["refuge"], d["refuge"]))
		"llm.incident": _log(a, "[color=#ff4d5e]incident LLM[/color] : %s" % d["kind"])
		"indicator": ind = d; _push_hist()
		"metrics": metrics = d
		"run.end":
			metrics = d
			var fi: Dictionary = d["indicators"]
			_banner("[b]Fin du run[/b] · %d/%d au refuge · %d victime(s) · %d maisons sinistrées · contexte commun moyen %.0f %% · %d appels LLM. Appuyez sur R pour relancer." % [fi["safe"], run_info.get("n_agents", 12), fi.get("victims", 0), fi.get("damage", {}).get("sinistree", 0), fi.get("common_context_avg", 0) * 100, d.get("calls_total", 0)])
		"run.speed":
			run_info["time_scale"] = d["scale"]
			_banner("[color=#53d6ff]Vitesse ×%s[/color] : 1 s réelle = %s s simulées" % [str(d["scale"]), str(d["scale"])])
		"explication":
			why_lbl.text = d["texte"]
			_why_taille(13)
			if d.get("general", false):                  # vue générale expliquée : montre l'habitant dont on parle
				why_sel = str(ev.get("agent", "")) if d["texte"] != "" else ""
				sel = why_sel
		"narration": _narrer(d, int(ev.get("seq", -1)))
		"narration.audio": _narrer_voix(ev)
		"film.fin": get_tree().quit()                 # fermeture normale : Godot termine le fichier vidéo
		"run.paused": paused = true
		"run.resumed": paused = false
		"command.ack":
			if d.get("cmd") == "camera" and agents.has(str(d.get("agent", ""))):   # régie (script de tournage) : suivre cet habitant, par ses yeux ou non
				sel = str(d["agent"])
				follow = true
				fpv = bool(d.get("fpv", false))
				fpv_look = Vector2.ZERO
			elif d.get("cmd") == "pause":
				paused = true
			elif d.get("cmd") == "resume":
				paused = false

## Narration (sim/narrateur.py) : on attend sa voix (Piper, envoyée juste après par la passerelle) pour l'afficher et la dire ensemble.
func _narrer(d: Dictionary, seq: int) -> void:
	narr_attente[seq] = [str(d["text"]), Time.get_ticks_msec() + 25000]    # pas de voix Piper d'ici là (longue phrase, machine chargée) : sans voix

## Voix du narrateur : WAV reçu de la passerelle, mis en file avec son texte, joué par Godot (donc présent dans un enregistrement vidéo).
func _narrer_voix(ev: Dictionary) -> void:
	var seq := int(ev.get("seq", -2))
	if not narr_attente.has(seq):
		return
	var son := AudioStreamWAV.load_from_buffer(Marshalls.base64_to_raw(str(ev.get("wav", ""))))
	narr_file.append([narr_attente[seq][0], son])
	narr_attente.erase(seq)

## Montre et dit la narration suivante, quand ni le narrateur ni la mairie ne parlent.
func _narrer_suivant() -> void:
	if narr_file.is_empty() or narr_son.playing or mairie_son.playing:
		return
	var n: Array = narr_file.pop_front()
	if n[1] == null and not narr_sous_titre:          # ni voix ni sous-titre : rien à montrer, on n'attend pas
		return
	narr_lbl.text = n[0]
	narr_lbl.size.y = 0
	var duree: float = max(5.0, n[0].split(" ").size() * 0.42)
	if n[1] != null:
		duree = n[1].get_length() + 1.2
		if narr_voix:
			narr_son.stream = n[1]
			narr_son.play()
	narr_fin = Time.get_ticks_msec() + int(duree * 1000.0)

## Sirène d'alerte (son fabriqué, aucun fichier) : deux montées et descentes de 3 s, entre 520 et 880 Hz.
func _sirene() -> AudioStreamWAV:
	var hz := 22050
	var n := hz * 6
	var data := PackedByteArray()
	data.resize(n * 2)
	var phase := 0.0
	for i in n:
		var t := float(i) / hz
		var f := 700.0 - 180.0 * cos(TAU * t / 3.0)
		phase += TAU * f / hz
		var enveloppe: float = min(1.0, t * 4.0) * min(1.0, (6.0 - t) * 2.0)
		var v := (sin(phase) + 0.3 * sin(2.0 * phase)) * 0.32 * enveloppe
		data.encode_s16(i * 2, int(clamp(v, -1.0, 1.0) * 32767.0))
	var w := AudioStreamWAV.new()
	w.format = AudioStreamWAV.FORMAT_16_BITS
	w.mix_rate = hz
	w.data = data
	return w

## Fond sonore de pluie et d'eau (bruit filtré, 4 s en boucle, aucun fichier).
func _pluie() -> AudioStreamWAV:
	var hz := 22050
	var n := hz * 4
	var data := PackedByteArray()
	data.resize(n * 2)
	var rng := RandomNumberGenerator.new()
	rng.seed = 7
	var bas := 0.0
	var tres_bas := 0.0
	for i in n:
		var blanc := rng.randf_range(-1.0, 1.0)
		bas += 0.18 * (blanc - bas)                 # pluie : bruit adouci
		tres_bas += 0.02 * (blanc - tres_bas)       # grondement de l'eau
		var goutte := rng.randf_range(-1.0, 1.0) * 0.5 if rng.randf() < 0.002 else 0.0
		var v := bas * 0.55 + tres_bas * 2.2 + goutte
		data.encode_s16(i * 2, int(clamp(v * 0.6, -1.0, 1.0) * 32767.0))
	var w := AudioStreamWAV.new()
	w.format = AudioStreamWAV.FORMAT_16_BITS
	w.mix_rate = hz
	w.data = data
	w.loop_mode = AudioStreamWAV.LOOP_FORWARD
	w.loop_end = n
	return w

## Narration restée sans voix (passerelle sans Piper, ou ancienne narration reçue à la connexion) : le sous-titre seul,
## jamais une autre voix (une seule voix dans tout le film : celle du narrateur).
func _narrer_secours() -> void:
	for seq in narr_attente.keys():
		if Time.get_ticks_msec() > narr_attente[seq][1]:
			narr_file.append([narr_attente[seq][0], null])
			narr_attente.erase(seq)
	_narrer_suivant()

## Début d'un run (run.start) : remet tout à zéro, construit le quartier, crée les habitants et leurs fiches.
func _start(d: Dictionary) -> void:
	fiches_dites.clear()
	run_info = d
	started = true
	paused = false
	network_up = true
	crue_rate = 0.0
	fpv_hidden = ""
	t_sim = d["t_start"]
	t_end = d["t_end"]
	hist.clear()
	journal.clear()
	beliefs.clear()
	last_think.clear()
	pulses.clear()
	for v in agents.values():
		v.queue_free()
	agents.clear()
	ainfo.clear()
	world.build(d)
	world.set_labels_visible(false)                  # la scène 3D reste sans texte ; le texte est dans les panneaux
	for c in cards.values():
		c[0].queue_free()
	cards.clear()
	if not shot.has("cam"):                           # cadrage initial adapté à la taille du quartier (WORLD_SCALE)
		focus = Vector3(-4, 0, 4) * world.S
		dist = 120.0 * sqrt(world.MX / 60.0)
	var order: Array = d["agents"].map(func(x): return x["id"])
	order.sort()
	world.cells.visible = show_cells
	for r in d["refuges"]:
		refuge_names[r["id"]] = r["name"]
	var rng := RandomNumberGenerator.new()
	rng.seed = 7
	var skins := [Color("f1c7a5"), Color("d9a47c"), Color("a8714f"), Color("7a4b31"), Color("e8b892")]
	var hairs := [Color("2b1d14"), Color("4a3020"), Color("111111"), Color("6b4a2a"), Color("8a8a8a")]
	var cloth := [Color("3b5b92"), Color("8f3b3b"), Color("3f7d5a"), Color("6a4f8f"), Color("9a6b2f"), Color("2f6f7a"), Color("555b66")]
	for info in d["agents"]:
		var v = AgentView.new()
		add_child(v)
		v.setup(info, skins[rng.randi() % skins.size()], hairs[rng.randi() % hairs.size()], cloth[rng.randi() % cloth.size()])
		v.set_id_color(Color.from_hsv(float(order.find(info["id"])) / max(1, order.size()), 0.7, 0.95))
		_card(info, v.id_col)
		var p0: Vector2 = world.push_out(Vector2(info["x"], info["z"]))
		v.position = Vector3(p0.x, world.walk_y(p0.x, p0.y), p0.y)
		v.target = v.position
		agents[info["id"]] = v
		ainfo[info["id"]] = info
		journal[info["id"]] = []
	if suivi != "" and agents.has(suivi):
		sel = suivi
		fpv = true
		fpv_look = Vector2.ZERO
	why_lbl.text = ""
	_banner("[b]Nouveau run[/b] %s · scénario %s · mode %s · %d habitants (%s pensent avec un LLM)%s" % [str(d.get("seed", "")), d["scenario"], d["mode"], d["n_agents"], ", ".join(d.get("llm_agents", [])), "  [color=#ffd23f]REJEU (aucun appel LLM)[/color]" if replay else ""])

## Ajoute une ligne au journal d'un habitant (affiché quand on le sélectionne).
func _log(a, s: String) -> void:
	if a == null or not journal.has(str(a)):
		return
	var j: Array = journal[str(a)]
	j.append("[color=#8899aa]%s[/color] %s" % [_hm(t_sim), s])
	if j.size() > 40:
		j.pop_front()

## Un message part : impulsion visuelle de l'auteur vers chaque destinataire (couleur selon le type, différente selon le canal) et ligne dans les journaux.
func _say(a: String, d: Dictionary) -> void:
	var col: Color = KIND_COL.get(d.get("kind", "message"), Color.WHITE)
	var to: Array = d.get("to", [])
	var via: Dictionary = d.get("canaux", {})
	for r in to:
		if agents.has(a) and agents.has(r):        # de vive voix : impulsion courte ; par le réseau : plus lente
			pulses.append({"from": agents[a], "to": agents[r], "t": 0.0, "dur": 0.7 if via.get(r, "") == "face_a_face" else 1.4, "col": col})
		_log(r, "[color=#53d6ff]reçoit[/color] de %s (%s) : « %s »" % [_name(a), CANAL_FR.get(via.get(r, ""), "?"), d["text"]])
	_log(a, "[color=#53d6ff]écrit[/color] à %s : « %s »" % [", ".join(to), d["text"]])
	if agents.has(a) and (suivi == "" or a == suivi or via.get(suivi, "") == "face_a_face"):   # suivi : seulement ce qu'il entend
		for v in agents.values():
			v.bubble.visible = false
			v.bubble_t = 0.0
		agents[a].say("« %s »" % d["text"].left(110), 5.0)
	var src := "" if d.get("origin", a) == a else "  [color=#9fb0c0](source d'origine : %s, %d relais)[/color]" % [_name(d.get("origin")), int(d.get("hops", 0))]
	var said: String = d["text"] if d["text"].length() <= 150 else d["text"].left(147) + "…"
	var chans := {}
	for r in to:
		chans[CANAL_FR.get(via.get(r, ""), "?")] = true
	_banner("[color=#%s][b]%s → %s[/b][/color] [color=#9fb0c0]%s · %s[/color]  « %s »%s" % [col.to_html(false), _name(a), ", ".join(to.map(func(x): return _name(x))), KIND_FR.get(d.get("kind", ""), ""), ", ".join(chans.keys()), said, src])

## Garde l'historique des indicateurs (contexte commun, convergence, à l'abri) pour le graphique.
func _push_hist() -> void:
	hist.append([t_sim, float(ind.get("common_context", 0)), float(ind.get("convergence_refuge", 0)), float(ind.get("safe_pct", 0))])
	if hist.size() > 600:
		hist.pop_front()
	chart.queue_redraw()

## Dessine le graphique de l'évolution des indicateurs dans le temps.
func _draw_chart() -> void:
	var w := chart.size.x
	var h := chart.size.y
	chart.draw_rect(Rect2(0, 0, w, h), Color(1, 1, 1, 0.04))
	for k in 5:
		chart.draw_line(Vector2(0, h * k / 4.0), Vector2(w, h * k / 4.0), Color(1, 1, 1, 0.06))
	var t0: float = run_info.get("t_start", 540.0)
	var span: float = max(1.0, t_end - t0)
	var cols := [Color("ffd23f"), Color("53d6ff"), Color("3ddc84")]
	for s in 3:
		var pts := PackedVector2Array()
		for p in hist:
			pts.append(Vector2((p[0] - t0) / span * w, h - p[s + 1] * h))
		if pts.size() > 1:
			chart.draw_polyline(pts, cols[s], 2.0, true)
	for m in [[run_info.get("update_at", 570.0), "mairie"], [565.0, ""]]:
		pass

# ---------- animation ----------
## Anime l'eau (montée progressive), l'orage, la nuit, les sirènes et chaque habitant.
func _animate(delta: float) -> void:
	level_shown = lerp(level_shown, level, min(1.0, delta * 2.0))
	storm = clamp((level_shown + 0.2) / 0.9, 0.0, 1.0)
	world.set_level(level_shown, storm)
	world.set_night(storm)
	bulletin_t = max(0.0, bulletin_t - delta)
	world.pulse(Time.get_ticks_msec() / 1000.0, bulletin_t > 0)
	rain_mat.albedo_color.a = 0.08 + 0.25 * storm
	rain.position = cam.global_position + Vector3(0, 18, 0) - cam.global_transform.basis.z * 20.0
	sun.light_energy = 1.35 - 0.6 * storm
	sun.light_color = Color("ffd6a8").lerp(Color("ff8a7a"), storm)
	sky_mat.sky_top_color = SKY_TOP.lerp(Color("2e2747"), storm)
	sky_mat.sky_horizon_color = SKY_HOR.lerp(Color("b4526a"), storm)
	sky_mat.ground_horizon_color = sky_mat.sky_horizon_color
	env.fog_density = (0.0002 + 0.0012 * storm) * clamp(110.0 / max(dist, 1.0), 0.12, 1.0)   # brume légère : l'image reste nette
	for id in agents:
		var v = agents[id]
		v.tick(delta, world.walk_y(v.position.x, v.position.z), id == sel)
	if sel != "" and agents.has(sel) and not fpv:
		ring.visible = true
		ring.position = agents[sel].position + Vector3(0, 0.05, 0)
	else:
		ring.visible = false
	for p in pulses:
		p["t"] += delta
	pulses = pulses.filter(func(p): return p["t"] < p["dur"] and is_instance_valid(p["from"]) and is_instance_valid(p["to"]))
	for wv in waves:
		wv["t"] += delta
	waves = waves.filter(func(wv): return wv["t"] < 2.5)
	_draw_fx()

var fx_mesh := ImmediateMesh.new()
var fx_inst: MeshInstance3D
## Dessine les effets en 3D : impulsions des messages entre habitants, ondes des bulletins, et liens de l'habitant sélectionné.
func _draw_fx() -> void:
	if fx_inst == null:
		fx_inst = MeshInstance3D.new()
		fx_inst.mesh = fx_mesh
		var m := StandardMaterial3D.new()
		m.shading_mode = BaseMaterial3D.SHADING_MODE_UNSHADED
		m.vertex_color_use_as_albedo = true
		m.transparency = BaseMaterial3D.TRANSPARENCY_ALPHA
		m.no_depth_test = true
		fx_inst.material_override = m
		fx_inst.cast_shadow = GeometryInstance3D.SHADOW_CASTING_SETTING_OFF
		add_child(fx_inst)
	fx_mesh.clear_surfaces()
	if suivi != "":                                   # suivi : les messages des autres ne sont pas visibles pour lui
		return
	if pulses.is_empty() and waves.is_empty() and (sel == "" or not agents.has(sel) or fpv):
		return
	fx_mesh.surface_begin(Mesh.PRIMITIVE_LINES)
	for p in pulses:                                  # impulsion qui voyage d'un habitant à l'autre (message)
		var a: Vector3 = p["from"].position + Vector3(0, 1.9, 0)
		var b: Vector3 = p["to"].position + Vector3(0, 1.9, 0)
		var u: float = p["t"] / p["dur"]
		var lift: float = min(14.0, a.distance_to(b) * 0.3)
		var prev := a
		for i in range(1, 21):
			var s := i / 20.0
			var q := a.lerp(b, s) + Vector3(0, sin(s * PI) * lift, 0)
			var c: Color = p["col"]
			c.a = 0.18 + 0.75 * clamp(1.0 - abs(s - u) * 5.0, 0.0, 1.0)
			fx_mesh.surface_set_color(c)
			fx_mesh.surface_add_vertex(prev)
			fx_mesh.surface_add_vertex(q)
			prev = q
		var head := a.lerp(b, u) + Vector3(0, sin(u * PI) * lift, 0)
		for k in 6:                                   # petite étoile au front de l'impulsion
			var ang := k * PI / 3.0
			fx_mesh.surface_set_color(p["col"])
			fx_mesh.surface_add_vertex(head)
			fx_mesh.surface_add_vertex(head + Vector3(cos(ang), sin(ang), 0) * 0.6)
	for wv in waves:                                  # onde d'un bulletin ou d'une rumeur
		var r: float = wv["t"] * 22.0
		var c: Color = wv["col"]
		c.a = clamp(1.0 - wv["t"] / 2.5, 0.0, 1.0)
		for i in 48:
			var a0 := i * TAU / 48.0
			var a1 := (i + 1) * TAU / 48.0
			fx_mesh.surface_set_color(c)
			fx_mesh.surface_add_vertex(wv["pos"] + Vector3(cos(a0) * r, 0, sin(a0) * r))
			fx_mesh.surface_add_vertex(wv["pos"] + Vector3(cos(a1) * r, 0, sin(a1) * r))
	if sel != "" and agents.has(sel) and not fpv:     # réseau de l'habitant sélectionné (pas en vue subjective : traits depuis l'œil)
		for c in ainfo[sel].get("contacts", []):
			if agents.has(c):
				fx_mesh.surface_set_color(Color(1, 0.88, 0.54, 0.35))
				fx_mesh.surface_add_vertex(agents[sel].position + Vector3(0, 0.3, 0))
				fx_mesh.surface_add_vertex(agents[c].position + Vector3(0, 0.3, 0))
		for c in ainfo[sel].get("family", []):           # famille (même foyer) : trait rose, plus haut
			if agents.has(c):
				fx_mesh.surface_set_color(Color(1, 0.62, 0.8, 0.8))
				fx_mesh.surface_add_vertex(agents[sel].position + Vector3(0, 0.7, 0))
				fx_mesh.surface_add_vertex(agents[c].position + Vector3(0, 0.7, 0))
	fx_mesh.surface_end()

# ---------- caméra ----------
## Souris et clavier : clic pour sélectionner, molette pour zoomer, glisser pour tourner, touches (vues, commandes) ; tout est ignoré pendant un film.
func _unhandled_input(e: InputEvent) -> void:
	if shot.has("film"):                              # film : souris et clavier ignorés (sinon la caméra bouge dans la vidéo)
		return
	if e is InputEventMouseButton:
		if e.button_index == MOUSE_BUTTON_WHEEL_UP and e.pressed:
			dist = max(8.0, dist * 0.9)
			if follow: follow_dist = max(8.0, follow_dist * 0.9)
		elif e.button_index == MOUSE_BUTTON_WHEEL_DOWN and e.pressed:
			dist = min(700.0, dist * 1.1)
			if follow: follow_dist = min(200.0, follow_dist * 1.1)
		elif e.button_index == MOUSE_BUTTON_RIGHT:
			dragging = 1 if e.pressed else 0
		elif e.button_index == MOUSE_BUTTON_MIDDLE:
			dragging = 2 if e.pressed else 0
		elif e.button_index == MOUSE_BUTTON_LEFT and e.pressed:
			_pick(e.position)
	elif e is InputEventMouseMotion and dragging > 0:
		if dragging == 1 and fpv:                      # vue subjective : tourner la tête
			fpv_look.x -= e.relative.x * 0.005
			fpv_look.y = clamp(fpv_look.y - e.relative.y * 0.004, -1.2, 1.2)
		elif dragging == 1:
			yaw -= e.relative.x * 0.005
			pitch = clamp(pitch + e.relative.y * 0.004, 0.15, 1.45)
		else:
			var r := cam.global_transform.basis.x
			var f := Vector3(-sin(yaw), 0, -cos(yaw))
			focus -= (r * e.relative.x - f * e.relative.y) * dist * 0.0015
	elif e is InputEventKey and e.pressed and not e.echo:
		match e.keycode:
			KEY_A: _on_button("alert")
			KEY_U: _on_button("rumor")
			KEY_B: _on_button("bridge")
			KEY_SPACE: _on_button("pause")
			KEY_M: _on_button("mode")
			KEY_N: _on_button("scen")
			KEY_R: _on_button("restart")
			KEY_G: _on_button("cells")
			KEY_C: _on_button("cine")
			KEY_F: _on_button("follow")
			KEY_V: _on_button("fpv")
			KEY_KP_ADD, KEY_PLUS, KEY_EQUAL: _on_button("faster")
			KEY_KP_SUBTRACT, KEY_MINUS: _on_button("slower")
			KEY_K: _on_button("network")
			KEY_H: _on_button("admin")
			KEY_L: _on_button("resultats")
			KEY_Y: _on_button("comparer")
			KEY_I: _on_button("text")
			KEY_J: narr_sous_titre = not narr_sous_titre    # sous-titre du narrateur : afficher / cacher
			KEY_O:                                    # voix du narrateur : couper / remettre (le sous-titre reste)
				narr_voix = not narr_voix
				if not narr_voix:
					narr_son.stop()
				_banner("[color=#ffd27f]Voix du narrateur : %s[/color]" % ("activée" if narr_voix else "coupée"))
			KEY_P:                                    # flou miniature (tilt-shift) : activer / couper
				cam_attr.dof_blur_far_enabled = not cam_attr.dof_blur_far_enabled
				cam_attr.dof_blur_near_enabled = cam_attr.dof_blur_far_enabled
			KEY_T: pitch = 1.42 if pitch < 1.3 else 0.72
			KEY_TAB:
				var ids := agents.keys()
				ids.sort()
				if not ids.is_empty():
					var i := ids.find(sel)
					sel = ids[(i + 1) % ids.size()]
			KEY_ESCAPE:
				sel = ""
				fpv = false

## Sélectionne l'habitant cliqué (dans la frise des habitants ou dans la scène 3D).
func _pick(p: Vector2) -> void:
	for id in pop_pos:                                # clic sur une pastille de la frise des habitants
		if p.distance_to(pop_pos[id]) < 11.0:
			sel = id
			return
	var best := ""
	var bd := 40.0
	for id in agents:
		var v = agents[id]
		if cam.is_position_behind(v.position):
			continue
		var sp := cam.unproject_position(v.position + Vector3(0, 1.0, 0))
		var dd := sp.distance_to(p)
		if dd < bd:
			bd = dd
			best = id
	sel = best

## Place la caméra selon le mode : vue libre, suivi d'un habitant, première personne, vue de dessus ou orbite lente, sans traverser les murs en sortant de la première personne.
func _camera(delta: float) -> void:
	if fpv and (sel == "" or not agents.has(sel)):
		fpv = false
	var hid := sel if fpv else ""                    # en vue subjective, on ne voit pas son propre corps
	if hid != fpv_hidden:
		if agents.has(fpv_hidden):
			agents[fpv_hidden].visible = true
		if agents.has(hid):
			agents[hid].visible = false
		fpv_hidden = hid
	if fpv:
		agents[sel].visible = false                   # agent_view.tick() le rend visible à chaque image
	if fpv:                                           # caméra dans la tête de l'habitant, en temps réel, dans le sens de sa marche
		var v = agents[sel]
		var a: float = v.rotation.y + fpv_look.x
		var dir := Vector3(sin(a) * cos(fpv_look.y), sin(fpv_look.y), cos(a) * cos(fpv_look.y))
		var eye: Vector3 = v.position + Vector3(0, 1.62, 0) + Vector3(sin(v.rotation.y), 0, cos(v.rotation.y)) * 0.2
		cam.fov = lerp(cam.fov, 72.0, min(1.0, delta * 1.8))
		_cam_vers(eye, eye + dir, delta, 10.0)
		fpv_was = true
		return
	cam.fov = lerp(cam.fov, 38.0, min(1.0, delta * 1.8))
	var mv := Vector3.ZERO
	var f := Vector3(-sin(yaw), 0, -cos(yaw))
	var r := Vector3(cos(yaw), 0, -sin(yaw))
	var clavier := not shot.has("film")
	if clavier and (Input.is_key_pressed(KEY_W) or Input.is_key_pressed(KEY_Z) or Input.is_key_pressed(KEY_UP)):
		mv += f
	if clavier and (Input.is_key_pressed(KEY_S) or Input.is_key_pressed(KEY_DOWN)):
		mv -= f
	if clavier and (Input.is_key_pressed(KEY_D) or Input.is_key_pressed(KEY_RIGHT)):
		mv += r
	if clavier and (Input.is_key_pressed(KEY_Q) or Input.is_key_pressed(KEY_LEFT)):
		mv -= r
	focus += mv * dist * 0.6 * delta
	if cine:
		yaw += delta * cine_v
	dist = max(4.0, dist + dist_v * delta)
	if follow and sel != "" and agents.has(sel):
		focus = focus.lerp(agents[sel].position, min(1.0, delta * 2.0))
		dist = lerp(dist, follow_dist, min(1.0, delta * 0.8))
	if fpv_was and follow and sel != "" and agents.has(sel):
		focus = agents[sel].position
		dist = follow_dist
	fpv_was = false
	var off := Vector3(sin(yaw) * cos(pitch), sin(pitch), cos(yaw) * cos(pitch)) * dist
	if cam.position == Vector3.ZERO:
		cam.position = focus + off
	_cam_vers(focus + off, focus + Vector3(0, 1, 0), delta, 3.0)
	var d := cam.position.distance_to(focus)
	cam_attr.dof_blur_far_distance = d * 1.15
	cam_attr.dof_blur_far_transition = d * 0.8
	cam_attr.dof_blur_near_distance = d * 0.55
	cam_attr.dof_blur_near_transition = d * 0.35

## Film (--plan) : applique les étapes du plan de caméra dont l'heure (secondes de film) est passée ; la caméra y va en douceur (_cam_vers).
func _appliquer_plan() -> void:
	while not plan.is_empty() and film_ms / 1000.0 >= float(plan[0]["t"]):
		var p: Dictionary = plan.pop_front()
		if p.has("focus"):
			focus = Vector3(float(p["focus"][0]), 0, float(p["focus"][1]))
		if p.has("dist"):
			dist = float(p["dist"])
		if p.has("yaw"):
			yaw = float(p["yaw"])
		if p.has("pitch"):
			pitch = float(p["pitch"])
		if p.has("cine"):
			cine = bool(p["cine"])
		if p.has("rot"):
			cine_v = float(p["rot"])
		if p.has("dist_v"):
			dist_v = float(p["dist_v"])
		if p.has("select"):
			sel = str(p["select"])
		if p.has("follow"):
			follow = bool(p["follow"])
		if p.has("follow_dist"):
			follow_dist = float(p["follow_dist"])
		if p.has("fpv"):
			fpv = bool(p["fpv"])
		if p.has("texte"):
			show_text = bool(p["texte"])
			txt.visible = show_text

## Amène la caméra vers une position et un point visé, en douceur : amortie, et encore plus lente juste après un changement
## de mode (entrée ou sortie de la vue par les yeux), pour un mouvement continu plutôt qu'une coupure.
func _cam_vers(pos: Vector3, vise: Vector3, delta: float, vitesse: float) -> void:
	if fpv != cam_mode:
		cam_mode = fpv
		cam_trans = 0.0
	cam_trans += delta
	var k: float = lerp(1.4, vitesse, smoothstep(0.0, 2.0, cam_trans))
	var cible := Transform3D(Basis(), pos).looking_at(vise, Vector3.UP)
	cam.global_transform = cam.global_transform.interpolate_with(cible, 1.0 - exp(-k * delta))

# ---------- panneaux ----------
## Formate une part (0 à 1) en pourcentage, tiret si elle manque.
func _pct(x) -> String:
	return "—" if x == null else "%d %%" % int(round(float(x) * 100))

## Petite barre de progression en caractères pour les panneaux.
func _bar(x: float, w := 16) -> String:
	var n := int(round(clamp(x, 0.0, 1.0) * w))
	return "█".repeat(n) + "░".repeat(w - n)

## Position du bord droit de la scène, à gauche des panneaux de droite.
func _bord_droit() -> float:
	return why_panel.position.x if why_panel.visible else right_panel.position.x

## Met à jour les panneaux texte : heure, indicateurs, état du pont et du réseau, refuges, habitant sélectionné et sa dernière décision.
func _hud() -> void:
	var maj := Time.get_ticks_msec() >= hud_ms or sel != hud_sel
	if maj:
		hud_ms = Time.get_ticks_msec() + 200
		hud_sel = sel
	var vs := get_viewport().get_visible_rect().size
	left_panel.size.y = vs.y - 28
	right_panel.position.x = vs.x - right_panel.size.x - 12
	why_panel.visible = why_lbl.text != ""
	for c in haut_droit:                              # pendant une explication, elle remplace les indicateurs ; le menu reste en bas
		if c.visible == why_panel.visible:
			c.visible = not why_panel.visible
			right_panel.size.y = 0
	right_panel.position.y = vs.y - right_panel.size.y - 14 if why_panel.visible else 14.0
	var bas_max: float = right_panel.position.y if suivi == "" else vs.y
	if why_attente > 0:
		why_attente -= 1
	elif why_panel.visible and why_fs > 9 and why_panel.position.y + why_panel.size.y > bas_max - 8.0:
		_why_taille(why_fs - 1)
	why_panel.position.x = vs.x - why_panel.size.x - 14.0
	title_panel.position.x = (324 + _bord_droit() - title_panel.size.x) * 0.5
	var ech: float = float(run_info.get("time_scale", 1))
	badge.text = ("● REJEU" if replay else "● EN DIRECT") + ("  ·  PAUSE" if paused else "  ×%s" % (str(int(ech)) if ech == int(ech) else str(ech)))
	(badge.get_theme_stylebox("normal") as StyleBoxFlat).bg_color = Color(0.2, 0.45, 0.85, 0.92) if replay else (Color(0.45, 0.45, 0.5, 0.92) if paused else Color(0.85, 0.1, 0.15, 0.92))
	badge.visible = shot.has("badge")                             # --badge=1 (vidéo de rendu) : run réel ou rejeu, et accélération, toujours à l'écran ; sinon dans le panneau de gauche
	badge.position = Vector2(title_panel.position.x + (title_panel.size.x - badge.size.x) * 0.5, title_panel.position.y + title_panel.size.y + 8) if title_panel.visible else Vector2(vs.x * 0.5 - badge.size.x * 0.5, 14)
	feed_panel.position.y = vs.y - feed_panel.size.y - 14
	_narrer_secours()
	if started and not pluie_son.playing:
		pluie_son.play()
	var parle := narr_son.playing or mairie_son.playing        # la pluie baisse quand une voix parle
	var cible := linear_to_db(0.08 + 0.5 * storm) - (9.0 if parle else 0.0)
	pluie_son.volume_db = lerp(pluie_son.volume_db, cible, 0.05)
	narr_lbl.visible = narr_sous_titre and suivi == "" and Time.get_ticks_msec() < narr_fin and narr_lbl.text != ""
	var gauche: float = 324.0 if show_text else 0.0
	var droite: float = _bord_droit() if show_text else vs.x
	narr_lbl.position.x = (gauche + droite - narr_lbl.size.x) * 0.5
	var dessous: float = fpv_panel.position.y if fpv_panel.visible else (feed_panel.position.y if feed_panel.visible and show_text else vs.y)
	narr_lbl.position.y = dessous - narr_lbl.size.y - 14
	for p in [left_panel, right_panel, title_panel]:  # suivi d'un habitant : pas d'informations que lui n'a pas
		p.visible = suivi == ""
	feed_panel.visible = suivi == "" and not feed.is_empty() and not fpv          # vue subjective : la fiche de l'habitant prend sa place
	vis.queue_redraw()
	var cnt := {}
	for v in agents.values():
		cnt[v.state] = cnt.get(v.state, 0) + 1
		if v.distress:
			cnt["distress"] = cnt.get("distress", 0) + 1
	title_lbl.text = "[b]CRUE À RIVE-CLAIRE[/b]  [color=#8899aa]%s · scénario %s[/color]\n[color=#3ddc84]%d au refuge[/color] · [color=#f4f1e8]%d en route[/color] · [color=#f2b134]%d se préparent[/color] · [color=#e5484d]%d bloqué(s)[/color] · [color=#9b8cff]%d à l'abri hors refuge[/color] · [color=#8fa3b8]%d chez soi[/color] · [color=#ff4d5e]%d en danger[/color] · [color=#c8323a]%d victime(s)[/color]" % [
		_hm(t_sim), run_info.get("scenario", "?"), cnt.get("arrived", 0), cnt.get("walking", 0), cnt.get("preparing", 0), cnt.get("blocked", 0), cnt.get("sheltered", 0), cnt.get("home", 0), cnt.get("distress", 0), cnt.get("victim", 0)]
	for id in (cards if maj else {}):                 # fiches des habitants, réécrites 5 fois par seconde
		var v = agents.get(id)
		if v == null:
			continue
		var c: Array = cards[id]
		var i: Dictionary = ainfo[id]
		var b: Dictionary = beliefs.get(id, {})
		var th: Dictionary = last_think.get(id, {})
		var eng := "règles" if i["kind"] == "rule" else ("LLM grand" if i["kind"] == "big" else "LLM compact")
		var st: Color = AgentView.STATE_COL.get(v.state, Color.WHITE)
		var t := "[b]%s · %s[/b]  [color=#8899aa]%s%s[/color]\n" % [id, i.get("name", ""), eng, "  · réfléchit…" if v.thinking else ""]
		t += "[color=#%s]%s[/color]  risque %s\n" % [st.to_html(false), AgentView.STATE_FR.get(v.state, v.state), _bar(float(b.get("risk", 0)) / 100.0, 10)]
		t += "[color=#aab8c6]%s[/color]" % (("« %s »" % str(th.get("why", "")).left(48)) if not th.is_empty() else str(i.get("situation", "")).left(52))
		c[1].text = t
		c[2].bg_color = Color(1, 0.88, 0.54, 0.16) if id == sel else Color(1, 1, 1, 0.05)
	var n: int = run_info.get("n_agents", 12)
	clock_lbl.text = "ALERTE · Rive-Claire   %s" % _hm(t_sim)
	var mode: String = run_info.get("mode", "?")
	var crue: Dictionary = run_info.get("crue", {})
	status_lbl.text = "%s · scénario %s · mode %s%s%s\nniveau d'eau %+.2f m · %s\n%s · l'eau monte de %.1f cm/min · réseau mobile %s" % [
		"connecté" if ws.get_ready_state() == WebSocketPeer.STATE_OPEN else "connexion à la passerelle…",
		run_info.get("scenario", "?"), mode + " · vitesse ×%s" % str(run_info.get("time_scale", 1)), "  · PAUSE" if paused else "", "  · REJEU" if replay else "", level, "vérité : pont %s" % str(truth.get("bridge", "?")).to_upper(),
		"crue %s" % crue.get("type", "?"), crue_rate, "OK" if network_up else "COUPÉ"]
	btns["pause"].text = "Reprendre (Espace)" if paused else "Pause (Espace)"
	btns["follow"].modulate = Color("ffe08a") if follow else Color.WHITE
	btns["fpv"].modulate = Color("ffe08a") if fpv else Color.WHITE
	btns["network"].modulate = Color.WHITE if network_up else Color(1, 1, 1, 0.4)
	btns["cine"].modulate = Color("ffe08a") if cine else Color.WHITE
	if maj and not ind.is_empty():
		var msgs: Dictionary = ind.get("messages", {})
		var load: Dictionary = ind.get("refuge_load", {})
		var s := "[b]Indicateurs[/b]  [color=#8899aa](calculés en flux par la passerelle, %s)[/color]\n" % _hm(t_sim)
		s += "[color=#3ddc84]Au refuge[/color]  %d / %d   %s\n" % [ind.get("safe", 0), n, _bar(float(ind.get("safe_pct", 0)))]
		s += "Départs  %d · délai moyen %s\n" % [ind.get("departed", 0), ("+%.1f min" % ind["depart_delay_avg"]) if ind.get("depart_delay_avg") != null else "—"]
		s += "[color=#ffd23f]Contexte commun[/color]  %s  [color=#8899aa](moyen %s)[/color]\n" % [_pct(ind.get("common_context")), _pct(ind.get("common_context_avg"))]
		s += "  exactitude : pont %s · refuge %s · danger %s\n" % [_pct(ind.get("exact_bridge")), _pct(ind.get("exact_refuge")), _pct(ind.get("exact_danger"))]
		s += "[color=#53d6ff]Convergence[/color]  refuge %s (%s) · pont %s (%s)\n" % [_pct(ind.get("convergence_refuge")), str(ind.get("refuge_mode", "—")), _pct(ind.get("convergence_bridge")), str(ind.get("bridge_mode", "—"))]
		s += "Messages  %d transmis · %d relayés · %d vérifiés · %d corrigés · %d rumeurs\n" % [msgs.get("message", 0) + msgs.get("observation", 0), msgs.get("relais", 0), ind.get("verified", 0), msgs.get("correction", 0), msgs.get("rumeur", 0)]
		s += "  relais de la rumeur avant correction : %d%s\n" % [ind.get("rumor_relays_before_correction", 0), " (corrigée)" if ind.get("rumor_corrected", false) else ""]
		var bc: Dictionary = ind.get("messages_by_canal", {})
		s += "  canaux : %d de vive voix · %d téléphone · %d groupe · [color=#ff9f1c]%d perdus[/color]\n" % [bc.get("face_a_face", 0), bc.get("telephone", 0), bc.get("groupe", 0), ind.get("messages_lost", 0)]
		for r in load:
			var l: Array = load[r]
			s += "%s  %d/%d  %s\n" % [refuge_names.get(r, r), l[0], l[1], _bar(float(l[0]) / max(1, l[1]), 12)]
			world.set_refuge(r, int(l[0]), int(l[1]), refuge_names.get(r, r))
		s += "Mobilité  %d bloqué(s) · %.1f min dans l'eau en moyenne\n" % [ind.get("blocked", 0), float(ind.get("wet_avg_min", 0))]
		var dmg: Dictionary = ind.get("damage", {})
		s += "[color=#c8323a]Conséquences[/color]  %d en danger (%d depuis le début) · %d victime(s)\n" % [ind.get("distress", 0), ind.get("exposed", 0), ind.get("victims", 0)]
		s += "  maisons : [color=#e8c547]%d dégâts légers[/color] · [color=#e8862a]%d graves[/color] · [color=#c8323a]%d sinistrées[/color] / %d\n" % [dmg.get("legers", 0), dmg.get("graves", 0), dmg.get("sinistree", 0), ind.get("houses", 0)]
		s += "[color=#8899aa]source : événement n°%s (%s), décalage %s ms[/color]\n" % [str(ind.get("source_seq", "")), str(ind.get("source_type", "")), str(ind.get("lag_ms", ""))]
		if not metrics.is_empty():
			s += "[b]Coût[/b]  %d appels LLM · %d+%d tokens · %d incidents · latence moy. %d ms" % [metrics.get("calls_total", 0), metrics.get("tokens_in", 0), metrics.get("tokens_out", 0), metrics.get("incidents", 0), metrics.get("avg_latency_ms", 0)]
		ind_lbl.text = s
	insp_panel.visible = suivi == "" and sel != "" and ainfo.has(sel) and not fpv and not (why_panel.visible and sel == why_sel)
	fpv_panel.visible = (fpv or suivi != "") and ainfo.has(sel)
	if fpv_panel.visible and suivi != "":
		_suivi_hud(vs)
	elif fpv_panel.visible:
		if maj:
			_fpv_hud(vs)
	if maj and sel != "" and ainfo.has(sel) and not fpv:
		var i: Dictionary = ainfo[sel]
		var b: Dictionary = beliefs.get(sel, {})
		var th: Dictionary = last_think.get(sel, {})
		var v = agents[sel]
		var eng := "règles explicites" if i["kind"] == "rule" else ("LLM grand · %s" % i.get("model", "")) if i["kind"] == "big" else ("LLM compact · %s" % i.get("model", ""))
		var ok := func(k: String, val) -> String:
			return "[color=#3ddc84]✓[/color]" if (k == "refuge" and (val in truth.get("refuges", []) or v.state == "arrived")) or (k != "refuge" and val == truth.get(k)) else "[color=#ff6b6b]✗[/color]"
		var s := "[b]%s · %s[/b]  [color=#8899aa]%s[/color]\n%s\n" % [sel, i.get("name", ""), eng, i.get("situation", "")]
		s += "Confiance officiel %d/5 · voisins %d/5 · mobilité %.2f · seuil %d\nContacts : %s\n" % [i["trust_off"], i["trust_nb"], i["mob"], i.get("threshold", 0), ", ".join(i.get("contacts", []))]
		var fam: Array = i.get("family", [])
		s += "[color=#ff9ecb]Famille %s[/color] : %s%s\nCanaux : %s\n" % [i.get("famille", "?"), ", ".join(fam.map(func(x): return _name(x))) if not fam.is_empty() else "vit seul(e)",
			(" · à charge : " + ", ".join(i.get("dependants", []))) if not i.get("dependants", []).is_empty() else "",
			", ".join(["de vive voix"] + i.get("canaux", []).map(func(x): return CANAL_FR.get(x, x)))]
		s += "État : [b]%s[/b] · risque perçu %d/100 %s\n" % [AgentView.STATE_FR.get(v.state, v.state), b.get("risk", 0), _bar(float(b.get("risk", 0)) / 100.0, 10)]
		if not b.is_empty():
			s += "Croit : pont %s %s · refuge %s %s · danger %s %s\n" % [b["bridge"], ok.call("bridge", b["bridge"]), b["refuge"], ok.call("refuge", b["refuge"]), "oui" if b["danger"] else "non", ok.call("danger", b["danger"])]
		if not th.is_empty():
			s += "\n[b]Dernière décision[/b] (%s%s%s) : %s\n[i]« %s »[/i]\n" % [th.get("decider", ""), (", API %s" % th["api"]) if th.get("api") != null else "", (", %d ms" % th["latency_ms"]) if th.get("latency_ms") != null else "", ACT_FR.get(th["action"], th["action"]), th["why"]]
			var rr: Array = th.get("retrieved", [])
			if not rr.is_empty():
				s += "[color=#8899aa]Retrouvé (RAG) :[/color]\n"
				for x in rr.slice(0, 4):
					s += "[color=#aab8c6]· %s[/color]\n" % str(x).left(150)
		s += "\n[b]Mémoire / journal[/b]\n"
		var j: Array = journal.get(sel, [])
		for x in j.slice(max(0, j.size() - 9)):
			s += x + "\n"
		insp.text = s

## Panneau du suivi d'un habitant (rejeu) : seulement ce qu'il vit et croit, pas la vérité du monde.
func _suivi_hud(vs: Vector2) -> void:            # suivi : ce que l'habitant vit et croit (pas la vérité du monde)
	var i: Dictionary = ainfo[sel]
	var v = agents[sel]
	var b: Dictionary = beliefs.get(sel, {})
	fpv_panel.size.y = 0
	fpv_panel.position = Vector2(14.0, vs.y - fpv_panel.size.y - 14.0)
	var st: Color = AgentView.STATE_COL.get(v.state, Color.WHITE)
	var s := "[b]%s par les yeux de %s[/b]  [color=#8899aa]%s[/color]\n" % [_hm(t_sim), i.get("name", ""), "règles" if i["kind"] == "rule" else str(i.get("model", "LLM"))]
	s += "[color=#%s]%s[/color] · %d cm d'eau à ses pieds · risque perçu %d/100\n" % [st.to_html(false), AgentView.STATE_FR.get(v.state, v.state), int(v.depth * 100), b.get("risk", 0)]
	if not b.is_empty():
		s += "Il croit : pont %s · refuge %s · danger %s\n" % [b["bridge"], refuge_names.get(b["refuge"], b["refuge"]), "oui" if b["danger"] else "non"]
	if shot.has("film"):                              # film : pas d'aide sur les touches
		fpv_lbl.text = s.strip_edges()
		return
	s += "[color=#ffd23f][b]PAUSE · Espace : continuer[/b][/color]" if paused else "[color=#8899aa]Espace : pause · clic droit + glisser : regarder autour · V : vue extérieure[/color]"
	fpv_lbl.text = s

## Panneau de la vue à la première personne : ce que l'habitant voit (eau) et sait, et sa dernière décision.
func _fpv_hud(vs: Vector2) -> void:              # vue subjective : ce que l'habitant voit et sait, en temps réel
	var i: Dictionary = ainfo[sel]
	var v = agents[sel]
	var b: Dictionary = beliefs.get(sel, {})
	var th: Dictionary = last_think.get(sel, {})
	fpv_panel.size.y = 0
	fpv_panel.position = Vector2((vs.x - fpv_panel.size.x) * 0.5, vs.y - fpv_panel.size.y - 14.0)
	var st: Color = AgentView.STATE_COL.get(v.state, Color.WHITE)
	var s := "[b]Par les yeux de %s · %s[/b]  [color=#8899aa]%s · clic droit + glisser : regarder · Tab : suivant · V : quitter[/color]\n" % [sel, i.get("name", ""), _hm(t_sim)]
	s += "[color=#%s]%s[/color] · %d cm d'eau à ses pieds · l'eau monte de %.1f cm/min · risque perçu %d/100%s\n" % [st.to_html(false), AgentView.STATE_FR.get(v.state, v.state),
		int(v.depth * 100), crue_rate, b.get("risk", 0), "" if network_up else " · [color=#ff9f1c]pas de réseau[/color]"]
	if not b.is_empty():
		s += "Croit : pont %s · refuge %s · danger %s\n" % [b["bridge"], refuge_names.get(b["refuge"], b["refuge"]), "oui" if b["danger"] else "non"]
	if not th.is_empty():
		s += "[i]« %s »[/i]\n" % th["why"]
	var j: Array = journal.get(sel, [])
	for x in j.slice(max(0, j.size() - 4)):
		s += x + "\n"
	fpv_lbl.text = s.strip_edges()

# ---------- repères visuels sans texte ----------
var pop_pos := {}
## Dessine les repères en 2D : barre de l'horloge simulée avec ses moments clés, état de la connexion, pause, attente de la simulation.
func _draw_vis() -> void:
	var vs := vis.size
	var now := Time.get_ticks_msec() / 1000.0
	var pulse := 0.5 + 0.5 * sin(now * 4.0)
	if suivi != "" and started:                       # suivi : ni horloge avec les événements à venir, ni niveau d'eau général
		return
	# horloge simulée : barre fine en haut de l'écran, du bleu (calme) au rouge (crue forte)
	var t0: float = run_info.get("t_start", 540.0)
	var u: float = clamp((t_sim - t0) / max(1.0, t_end - t0), 0.0, 1.0)
	vis.draw_rect(Rect2(0, 0, vs.x, 7), Color(0, 0, 0, 0.35))
	vis.draw_rect(Rect2(0, 0, vs.x * u, 7), Color("4da3ff").lerp(Color("ff4d5e"), storm))
	for m in [run_info.get("update_at", -1.0), run_info.get("bridge_close_at", -1.0)]:   # repères : mise à jour de la mairie, fermeture du pont
		if m != null and float(m) > t0:
			var mx: float = (float(m) - t0) / max(1.0, t_end - t0) * vs.x
			vis.draw_rect(Rect2(mx - 1, 0, 2, 12), Color(1, 1, 1, 0.7))
	# liaison avec la simulation : point vert (en direct), orange (connecté, en attente), gris (déconnecté)
	var live := ws.get_ready_state() == WebSocketPeer.STATE_OPEN
	var cc := Color("3ddc84") if live and started else (Color("f2b134") if live else Color("8a8f98"))
	var rx: float = _bord_droit() - 14 if show_text else vs.x    # bord droit de la scène (avant la colonne de droite)
	vis.draw_circle(Vector2(rx - 22, 26), 7.0 + (pulse * 2.0 if not started else 0.0), cc)
	if replay:                                        # rejeu : anneau autour du point
		vis.draw_arc(Vector2(rx - 22, 26), 12, 0, TAU, 32, Color(1, 1, 1, 0.8), 2.0)
	if paused:                                        # pause : deux barres
		vis.draw_rect(Rect2(vs.x * 0.5 - 14, 22, 9, 30), Color(1, 1, 1, 0.85))
		vis.draw_rect(Rect2(vs.x * 0.5 + 5, 22, 9, 30), Color(1, 1, 1, 0.85))
	if not started:                                   # en attente de la simulation : onde au centre
		var r := fmod(now, 2.0) * 60.0
		vis.draw_arc(vs * 0.5, r, 0, TAU, 64, Color(1, 1, 1, 0.6 * (1.0 - r / 120.0)), 3.0)
		vis.draw_circle(vs * 0.5, 8, Color(1, 1, 1, 0.8))
		return
	# niveau de l'eau : jauge verticale à gauche
	var gx: float = rx - 30.0 if show_text else 22.0
	var gy := vs.y * 0.3
	var gh := vs.y * 0.4
	var f: float = clamp((level_shown + 1.35) / 2.3, 0.0, 1.0)
	vis.draw_rect(Rect2(gx, gy, 12, gh), Color(0, 0, 0, 0.35))
	vis.draw_rect(Rect2(gx, gy + gh * (1.0 - f), 12, gh * f), Color("8a6f45").lerp(Color("d7263d"), storm))
	vis.draw_rect(Rect2(gx - 3, gy + gh * (1.0 - 1.35 / 2.3), 18, 2), Color(1, 1, 1, 0.6))     # hauteur des quais
	# habitants : une pastille par personne, couleur du gilet (état), anneau violet/cyan pour les LLM, qui pulse quand il réfléchit
	pop_pos.clear()
	if show_text:                                     # les fiches de la colonne de gauche remplacent la frise de pastilles
		return
	var ids := agents.keys()
	ids.sort()
	var x0 := 28.0
	var y0 := vs.y - 30.0
	for i in ids.size():
		var id: String = ids[i]
		var v = agents[id]
		var c := Vector2(x0 + (i % 40) * 26.0, y0 - int(i / 40) * 26.0)
		pop_pos[id] = c
		vis.draw_circle(c, 9.0, AgentView.STATE_COL.get(v.state, Color.WHITE))
		vis.draw_rect(Rect2(c.x - 6, c.y + 14, 12, 4), v.id_col)       # couleur d'identifiant = casquette de l'habitant
		var k: String = ainfo[id].get("kind", "rule")
		if k != "rule":
			var oc := Color("b48cff") if k == "big" else Color("53d6ff")
			oc.a = (0.4 + 0.6 * pulse) if v.thinking else 0.8
			vis.draw_arc(c, 12.0 + (pulse * 2.0 if v.thinking else 0.0), 0, TAU, 24, oc, 2.0)
		if id == sel:
			vis.draw_arc(c, 16.0, 0, TAU, 24, Color("ffe08a"), 2.5)
	# habitant sélectionné : risque perçu (barre) et justesse de ses croyances (pont, refuge, danger : vert = juste, rouge = faux)
	if sel != "" and agents.has(sel) and pop_pos.has(sel):
		var b: Dictionary = beliefs.get(sel, {})
		var base: Vector2 = pop_pos[sel] + Vector2(-10, -30)
		var risk: float = clamp(float(b.get("risk", 0)) / 100.0, 0.0, 1.0)
		vis.draw_rect(Rect2(base.x, base.y - 60, 8, 60), Color(0, 0, 0, 0.4))
		vis.draw_rect(Rect2(base.x, base.y - 60 * risk, 8, 60 * risk), Color("3ddc84").lerp(Color("ff4d5e"), risk))
		if not b.is_empty():
			var v = agents[sel]
			var oks := [b["bridge"] == truth.get("bridge"), b["refuge"] in truth.get("refuges", []) or v.state == "arrived", b["danger"] == truth.get("danger")]
			for j in 3:
				vis.draw_circle(base + Vector2(22, -50 + j * 20), 6.0, Color("3ddc84") if oks[j] else Color("ff4d5e"))
