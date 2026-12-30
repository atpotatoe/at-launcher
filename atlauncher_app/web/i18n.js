/**
 * AT Launcher — Multi-Language Internationalization Engine (v0.3.0-beta)
 * Supports: English (en), Español (es), Português (pt), Français (fr), Deutsch (de), 日本語 (ja).
 * Translates both static DOM text/placeholders/tooltips and dynamic JS renders in real time.
 */
(function () {
  'use strict';

  const LANGUAGES = {
    en: { label: 'English', locale: 'en-US', alphaBadge: 'BETA' },
    es: { label: 'Español', locale: 'es-ES', alphaBadge: 'BETA' },
    pt: { label: 'Português', locale: 'pt-BR', alphaBadge: 'BETA' },
    fr: { label: 'Français', locale: 'fr-FR', alphaBadge: 'BÊTA' },
    de: { label: 'Deutsch', locale: 'de-DE', alphaBadge: 'BETA' },
    ja: { label: '日本語', locale: 'ja-JP', alphaBadge: 'ベータ' },
  };

  // Array order per Spanish source phrase: [en, pt, fr, de, ja]
  const TABLE = {
    // Brand & Beta badge
    'BETA': ['BETA', 'BETA', 'BÊTA', 'BETA', 'ベータ'],
    'Versión beta': ['Beta release', 'Versão beta', 'Version bêta', 'Beta-Version', 'ベータ版'],
    'Versión {v} • Beta': ['Version {v} • Beta', 'Versão {v} • Beta', 'Version {v} • Bêta', 'Version {v} • Beta', 'バージョン {v} • ベータ'],
    'Versión v0.3.0-beta': ['Version v0.3.0-beta', 'Versão v0.3.0-beta', 'Version v0.3.0-beta', 'Version v0.3.0-beta', 'バージョン v0.3.0-beta'],

    // Left Navigation Rail
    'Navegación principal': ['Main navigation', 'Navegação principal', 'Navigation principale', 'Hauptnavigation', 'メインナビゲーション'],
    'Tienda de mods': ['Mod store', 'Loja de mods', 'Boutique de mods', 'Mod-Store', 'Modストア'],
    'General': ['General', 'Geral', 'Général', 'Allgemein', '一般'],
    'Ejecutable o carpeta del juego (.exe o binario Linux)': ['Game executable or folder (.exe or Linux binary)', 'Executável ou pasta do jogo (.exe ou binário Linux)', 'Exécutable ou dossier du jeu (.exe ou binaire Linux)', 'Programmdatei oder Spielordner (.exe oder Linux-Binary)', 'ゲームの実行ファイルまたはフォルダ（.exe または Linux バイナリ）'],
    'Selecciona el archivo ejecutable o la carpeta raíz; AT Launcher detectará el nombre, la arquitectura y su portada automáticamente.': ['Pick the executable or the game\'s root folder; AT Launcher detects its name, architecture and cover automatically.', 'Selecione o executável ou a pasta raiz; o AT Launcher detecta o nome, a arquitetura e a capa automaticamente.', 'Choisissez l’exécutable ou le dossier racine ; AT Launcher détecte le nom, l’architecture et la jaquette automatiquement.', 'Wähle die Programmdatei oder den Hauptordner; AT Launcher erkennt Name, Architektur und Cover automatisch.', '実行ファイルまたはルートフォルダを選ぶと、AT Launcher が名前・アーキテクチャ・カバーを自動検出します。'],
    'Buscar juego en el catálogo de Thunderstore': ['Search the Thunderstore catalog', 'Buscar jogo no catálogo do Thunderstore', 'Rechercher un jeu dans le catalogue Thunderstore', 'Spiel im Thunderstore-Katalog suchen', 'Thunderstore カタログでゲームを検索'],
    'Haz clic en cualquier comunidad para rellenar su nombre, identificador de mods y portada oficial.': ['Click any community to fill in its name, mod identifier and official cover.', 'Clique em qualquer comunidade para preencher o nome, o identificador de mods e a capa oficial.', 'Cliquez sur une communauté pour remplir son nom, son identifiant de mods et sa jaquette officielle.', 'Klicke auf eine Community, um Name, Mod-Kennung und offizielles Cover einzutragen.', 'コミュニティをクリックすると、名前・Mod 識別子・公式カバーが入力されます。'],
    'Elegir imagen local': ['Choose local image', 'Escolher imagem local', 'Choisir une image locale', 'Lokales Bild wählen', 'ローカル画像を選択'],
    'Configuración inicial': ['Initial setup', 'Configuração inicial', 'Configuration initiale', 'Ersteinrichtung', '初期設定'],
    'Nombre visible': ['Display name', 'Nome visível', 'Nom affiché', 'Anzeigename', '表示名'],
    'Slug de Thunderstore (opcional)': ['Thunderstore slug (optional)', 'Slug do Thunderstore (opcional)', 'Slug Thunderstore (facultatif)', 'Thunderstore-Slug (optional)', 'Thunderstore スラッグ（任意）'],
    'AppID Steam para portada (auto)': ['Steam AppID for the cover (auto)', 'AppID Steam para a capa (auto)', 'AppID Steam pour la jaquette (auto)', 'Steam-AppID für das Cover (auto)', 'カバー用 Steam AppID（自動）'],
    'Entorno de ejecución': ['Runtime', 'Ambiente de execução', 'Environnement d’exécution', 'Laufzeitumgebung', '実行環境'],
    'Automático (Proton para .exe / Nativo para Linux)': ['Automatic (Proton for .exe / native for Linux)', 'Automático (Proton para .exe / nativo para Linux)', 'Automatique (Proton pour .exe / natif pour Linux)', 'Automatisch (Proton für .exe / nativ für Linux)', '自動（.exe は Proton / Linux はネイティブ）'],
    'Automático (BepInEx por defecto)': ['Automatic (BepInEx by default)', 'Automático (BepInEx por padrão)', 'Automatique (BepInEx par défaut)', 'Automatisch (standardmäßig BepInEx)', '自動（既定は BepInEx）'],
    'Carpeta de mods (sin cargador DLL)': ['Mod folder (no DLL loader)', 'Pasta de mods (sem carregador DLL)', 'Dossier de mods (sans chargeur DLL)', 'Mod-Ordner (ohne DLL-Loader)', 'Mod フォルダ（DLL ローダーなし）'],
    'Subcarpeta de mods dentro del juego': ['Mod subfolder inside the game', 'Subpasta de mods dentro do jogo', 'Sous-dossier de mods dans le jeu', 'Mod-Unterordner im Spiel', 'ゲーム内の Mod サブフォルダ'],
    'Prefijo Proton aislado automático • Ejecución directa • Portada y Banner automáticos': ['Automatic isolated Proton prefix • Direct execution • Automatic cover and banner', 'Prefixo Proton isolado automático • Execução direta • Capa e banner automáticos', 'Préfixe Proton isolé automatique • Exécution directe • Jaquette et bannière automatiques', 'Automatisches isoliertes Proton-Präfix • Direktstart • Cover und Banner automatisch', '自動分離 Proton プレフィックス • 直接起動 • カバーとバナーを自動取得'],
    '/ruta/al/Juego/Game.exe o carpeta del juego': ['/path/to/Game/Game.exe or game folder', '/caminho/do/Jogo/Game.exe ou pasta do jogo', '/chemin/vers/Jeu/Game.exe ou dossier du jeu', '/pfad/zum/Spiel/Game.exe oder Spielordner', '/path/to/Game/Game.exe またはゲームフォルダ'],
    'Ej. Lethal Company': ['e.g. Lethal Company', 'Ex. Lethal Company', 'Ex. Lethal Company', 'z. B. Lethal Company', '例: Lethal Company'],
    'Ej. lethal-company': ['e.g. lethal-company', 'Ex. lethal-company', 'Ex. lethal-company', 'z. B. lethal-company', '例: lethal-company'],
    'Ej. 1966720': ['e.g. 1966720', 'Ex. 1966720', 'Ex. 1966720', 'z. B. 1966720', '例: 1966720'],
    'Suelta para instalar': ['Drop to install', 'Solte para instalar', 'Déposez pour installer', 'Zum Installieren ablegen', 'ドロップしてインストール'],
    'Los mods (.zip, .7z, .rar, .dll) se instalan en {game}. Un ejecutable añade un juego.': ['Mods (.zip, .7z, .rar, .dll) are installed into {game}. An executable adds a game.', 'Mods (.zip, .7z, .rar, .dll) são instalados em {game}. Um executável adiciona um jogo.', 'Les mods (.zip, .7z, .rar, .dll) sont installés dans {game}. Un exécutable ajoute un jeu.', 'Mods (.zip, .7z, .rar, .dll) werden in {game} installiert. Eine ausführbare Datei fügt ein Spiel hinzu.', 'Mod（.zip、.7z、.rar、.dll）は{game}にインストールされます。実行ファイルはゲームを追加します。'],
    'Un ejecutable añade un juego.': ['An executable adds a game.', 'Um executável adiciona um jogo.', 'Un exécutable ajoute un jeu.', 'Eine ausführbare Datei fügt ein Spiel hinzu.', '実行ファイルはゲームを追加します。'],
    'Importando {name}...': ['Importing {name}...', 'Importando {name}...', 'Importation de {name}...', '{name} wird importiert...', '{name} をインポート中...'],
    'No se pudo leer el archivo': ['Could not read the file', 'Não foi possível ler o arquivo', 'Impossible de lire le fichier', 'Die Datei konnte nicht gelesen werden', 'ファイルを読み込めませんでした'],
    'Elige un juego antes de instalar mods.': ['Choose a game before installing mods.', 'Escolha um jogo antes de instalar mods.', 'Choisissez un jeu avant d’installer des mods.', 'Wähle ein Spiel, bevor du Mods installierst.', 'Modをインストールする前にゲームを選んでください。'],
    'Elige el ejecutable de {name} con "Elegir binario" para confirmar su ruta.': ['Pick {name}\'s executable with "Choose binary" to confirm its path.', 'Escolha o executável de {name} em "Escolher binário" para confirmar o caminho.', 'Choisissez l’exécutable de {name} avec « Choisir le binaire » pour confirmer son chemin.', 'Wähle die ausführbare Datei von {name} über „Binärdatei wählen“, um den Pfad zu bestätigen.', '「バイナリを選択」で{name}の実行ファイルを選び、パスを確認してください。'],
    'Elegir binario': ['Choose binary', 'Escolher binário', 'Choisir le binaire', 'Binärdatei wählen', 'バイナリを選択'],
    'No se puede instalar {name}: usa .zip, .7z, .rar o .dll para mods, o un ejecutable para añadir un juego.': ['Can\'t install {name}: use .zip, .7z, .rar or .dll for mods, or an executable to add a game.', 'Não é possível instalar {name}: use .zip, .7z, .rar ou .dll para mods, ou um executável para adicionar um jogo.', 'Impossible d’installer {name} : utilisez .zip, .7z, .rar ou .dll pour les mods, ou un exécutable pour ajouter un jeu.', '{name} kann nicht installiert werden: nutze .zip, .7z, .rar oder .dll für Mods oder eine ausführbare Datei, um ein Spiel hinzuzufügen.', '{name} はインストールできません。Modには .zip、.7z、.rar、.dll を、ゲームの追加には実行ファイルを使ってください。'],
    'No hay paquetes que coincidan con la búsqueda actual.': ['No packages match the current search.', 'Nenhum pacote corresponde à busca atual.', 'Aucun paquet ne correspond à la recherche.', 'Keine Pakete passen zur aktuellen Suche.', '現在の検索に一致するパッケージはありません。'],
    'Actualización': ['Update', 'Atualização', 'Mise à jour', 'Update', 'アップデート'],
    'descargas': ['downloads', 'downloads', 'téléchargements', 'Downloads', 'ダウンロード'],
    'Dependencias': ['Dependencies', 'Dependências', 'Dépendances', 'Abhängigkeiten', '依存関係'],
    'Se instalan automáticamente.': ['Installed automatically.', 'Instaladas automaticamente.', 'Installées automatiquement.', 'Werden automatisch installiert.', '自動的にインストールされます。'],
    'Cargando versiones...': ['Loading versions...', 'Carregando versões...', 'Chargement des versions...', 'Versionen werden geladen...', 'バージョンを読み込み中...'],
    'Detalles del mod': ['Mod details', 'Detalhes do mod', 'Détails du mod', 'Mod-Details', 'Modの詳細'],
    'Cerrar detalles': ['Close details', 'Fechar detalhes', 'Fermer les détails', 'Details schließen', '詳細を閉じる'],
    'Disco': ['Disk', 'Disco', 'Disque', 'Festplatte', 'ディスク'],
    'Mods': ['Mods', 'Mods', 'Mods', 'Mods', 'Mod'],
    'Página del juego': ['Game page', 'Página do jogo', 'Page du jeu', 'Spielseite', 'ゲームページ'],
    'Este juego': ['This game', 'Este jogo', 'Ce jeu', 'Dieses Spiel', 'このゲーム'],
    'Proton y runners': ['Proton & runners', 'Proton e runners', 'Proton et runners', 'Proton & Runner', 'Protonとランナー'],
    'Perfil': ['Profile', 'Perfil', 'Profil', 'Profil', 'プロファイル'],
    'Contraer barra lateral': ['Collapse sidebar', 'Recolher barra lateral', 'Réduire la barre latérale', 'Seitenleiste einklappen', 'サイドバーを折りたたむ'],
    'Expandir barra lateral': ['Expand sidebar', 'Expandir barra lateral', 'Déplier la barre latérale', 'Seitenleiste ausklappen', 'サイドバーを展開'],
    'Alternar favorito': ['Toggle favorite', 'Alternar favorito', 'Basculer le favori', 'Favorit umschalten', 'お気に入りを切り替え'],
    'Biblioteca': ['Library', 'Biblioteca', 'Bibliothèque', 'Bibliothek', 'ライブラリ'],
    'Juego seleccionado': ['Selected game', 'Jogo selecionado', 'Jeu sélectionné', 'Ausgewähltes Spiel', '選択中のゲーム'],
    'Sin juegos': ['No games', 'Sem jogos', 'Aucun jeu', 'Keine Spiele', 'ゲームなし'],
    'Mods Instalados': ['Installed Mods', 'Mods Instalados', 'Mods Installés', 'Installierte Mods', '導入済みMod'],
    'Editor de Config': ['Config Editor', 'Editor de Config', 'Éditeur Config', 'Konfig-Editor', '設定エディター'],
    'Logs (BepInEx)': ['Logs (BepInEx)', 'Logs (BepInEx)', 'Journaux (BepInEx)', 'Protokolle (BepInEx)', 'ログ (BepInEx)'],
    'Logs': ['Logs', 'Logs', 'Journaux', 'Protokolle', 'ログ'],
    'Sistema / Proton': ['System / Proton', 'Sistema / Proton', 'Système / Proton', 'System / Proton', 'システム / Proton'],
    'Sistema / Doorstop': ['System / Doorstop', 'Sistema / Doorstop', 'Système / Doorstop', 'System / Doorstop', 'システム / Doorstop'],
    'Iniciar con Mods': ['Launch Modded', 'Iniciar com Mods', 'Lancer avec Mods', 'Mit Mods starten', 'Mod有効で起動'],
    'Iniciar Vanilla': ['Launch Vanilla', 'Iniciar Vanilla', 'Lancer Vanilla', 'Vanilla starten', 'バニラで起動'],
    'Ajustes y Perfiles': ['Settings & Profiles', 'Ajustes e Perfis', 'Paramètres & Profils', 'Einstellungen & Profile', '設定とプロファイル'],
    'Ajustes': ['Settings', 'Ajustes', 'Paramètres', 'Einstellungen', '設定'],
    'Perfiles': ['Profiles', 'Perfis', 'Profils', 'Profile', 'プロファイル'],
    'Información': ['About', 'Informações', 'Informations', 'Info', '情報'],

    // Library Header & Tabs
    'Categorías de biblioteca': ['Library categories', 'Categorias da biblioteca', 'Catégories de bibliothèque', 'Bibliothekskategorien', 'ライブラリカテゴリ'],
    'Juegos en biblioteca': ['Games in library', 'Jogos na biblioteca', 'Jeux dans la bibliothèque', 'Spiele in der Bibliothek', 'ライブラリ内のゲーム'],
    'Vista de detalles de biblioteca': ['Library details view', 'Visão detalhada da biblioteca', 'Vue détaillée de la bibliothèque', 'Detailansicht der Bibliothek', 'ライブラリ詳細表示'],
    'Añadir juego': ['Add game', 'Adicionar jogo', 'Ajouter un jeu', 'Spiel hinzufügen', 'ゲームを追加'],
    'Todos los juegos': ['All games', 'Todos os jogos', 'Tous les jeux', 'Alle Spiele', 'すべてのゲーム'],
    'Favoritos': ['Favorites', 'Favoritos', 'Favoris', 'Favoriten', 'お気に入り'],
    'Locales / Externos': ['Local / Custom', 'Locais / Externos', 'Locaux / Externes', 'Lokal / Extern', 'ローカル / 外部'],
    'Sin mods': ['No mods', 'Sem mods', 'Sans mods', 'Ohne Mods', 'Modなし'],
    'Buscar juego...': ['Search game...', 'Buscar jogo...', 'Rechercher un jeu...', 'Spiel suchen...', 'ゲームを検索...'],
    'Buscar juego en biblioteca': ['Search game in library', 'Buscar jogo na biblioteca', 'Rechercher un jeu dans la bibliothèque', 'Spiel in Bibliothek suchen', 'ライブラリ内のゲームを検索'],
    'Modo de vista': ['View mode', 'Modo de exibição', "Mode d'affichage", 'Ansichtsmodus', '表示モード'],
    'Cuadrícula': ['Grid', 'Grade', 'Grille', 'Raster', 'グリッド'],
    'Detalles': ['Details', 'Detalhes', 'Détails', 'Details', '詳細'],
    'Filtrar y ordenar': ['Filter & sort', 'Filtrar e ordenar', 'Filtrer et trier', 'Filtern & sortieren', 'フィルターと並び替え'],

    // Library Cards & Details View
    'Instalado': ['Installed', 'Instalado', 'Installé', 'Installiert', 'インストール済み'],
    'No instalado': ['Not installed', 'Não instalado', 'Non installé', 'Nicht installiert', '未インストール'],
    'Catálogo': ['Catalog', 'Catálogo', 'Catalogue', 'Katalog', 'カタログ'],
    'Con Mods': ['Modded', 'Com Mods', 'Avec Mods', 'Mit Mods', 'Mod起動'],
    'Jugar': ['Play', 'Jogar', 'Jouer', 'Spielen', 'プレイ'],
    'Gestionar mods': ['Manage mods', 'Gerenciar mods', 'Gérer les mods', 'Mods verwalten', 'Modを管理'],
    'Gestionar Mods': ['Manage Mods', 'Gerenciar Mods', 'Gérer les Mods', 'Mods verwalten', 'Modを管理'],
    'Gestionar perfiles': ['Manage profiles', 'Gerenciar perfis', 'Gérer les profils', 'Profile verwalten', 'プロファイル管理'],
    'Ajustes del juego': ['Game settings', 'Ajustes do jogo', 'Paramètres du jeu', 'Spieleinstellungen', 'ゲーム設定'],
    'Ajustes y rutas del juego': ['Game settings & paths', 'Ajustes e caminhos do jogo', 'Paramètres et chemins du jeu', 'Spieleinstellungen & Pfade', 'ゲーム設定とパス'],
    'Favorito': ['Favorite', 'Favorito', 'Favori', 'Favorit', 'お気に入り'],
    'Marcar como favorito': ['Mark as favorite', 'Marcar como favorito', 'Marquer comme favori', 'Als Favorit markieren', 'お気に入りに登録'],
    'Portada': ['Cover', 'Capa', 'Jaquette', 'Cover', 'カバー'],
    'Banner': ['Banner', 'Banner', 'Bannière', 'Banner', 'バナー'],
    'Auto-extraer': ['Auto-extract', 'Auto-extrair', 'Auto-extraire', 'Auto-Extrakt', '自動取得'],
    'Cambiar portada': ['Change cover', 'Alterar capa', 'Changer jaquette', 'Cover ändern', 'カバーを変更'],
    'Cambiar banner': ['Change banner', 'Alterar banner', 'Changer bannière', 'Banner ändern', 'バナーを変更'],
    'Re-extraer portadas automáticamente': ['Re-extract covers automatically', 'Reextrair capas automaticamente', 'Réextraire les jaquettes automatiquement', 'Cover automatisch neu laden', 'カバーを自動再取得'],
    'Tamaño en disco': ['Disk size', 'Tamanho em disco', 'Taille disque', 'Speichergröße', 'ディスク容量'],
    'Última actualización': ['Last updated', 'Última atualização', 'Dernière mise à jour', 'Zuletzt aktualisiert', '最終更新'],
    'Versión': ['Version', 'Versão', 'Version', 'Version', 'バージョン'],
    'Listo': ['Ready', 'Pronto', 'Prêt', 'Bereit', '準備完了'],
    'Actividad': ['Activity', 'Atividade', 'Activité', 'Aktivität', 'アクティビティ'],
    'Tiempo total jugado': ['Total playtime', 'Tempo total jogado', 'Temps de jeu total', 'Gesamte Spielzeit', '総プレイ時間'],
    'Mods configurados': ['Configured mods', 'Mods configurados', 'Mods configurés', 'Konfigurierte Mods', '設定済みMod'],
    '0 mods • Perfil: Default': ['0 mods • Profile: Default', '0 mods • Perfil: Default', '0 mods • Profil : Default', '0 Mods • Profil: Default', '0 個のMod • プロファイル: Default'],
    'Juego • Perfil: Default': ['Game • Profile: Default', 'Jogo • Perfil: Default', 'Jeu • Profil : Default', 'Spiel • Profil: Default', 'ゲーム • プロファイル: Default'],
    '0 mods instalados': ['0 installed mods', '0 mods instalados', '0 mods installés', '0 installierte Mods', '導入済みMod 0 個'],
    'Estado del juego': ['Game status', 'Status do jogo', 'État du jeu', 'Spielstatus', 'ゲーム状態'],
    'Plataforma': ['Platform', 'Plataforma', 'Plateforme', 'Plattform', 'プラットフォーム'],
    'ID de Steam': ['Steam ID', 'ID da Steam', 'ID Steam', 'Steam-ID', 'Steam ID'],
    'Origen': ['Source', 'Origem', 'Origine', 'Quelle', 'ソース'],
    'Local (Ejecutable)': ['Local (Executable)', 'Local (Executável)', 'Local (Exécutable)', 'Lokal (Programmdatei)', 'ローカル (実行ファイル)'],
    'Cargador': ['Loader', 'Carregador', 'Chargeur', 'Loader', 'ローダー'],
    'Última sesión': ['Last session', 'Última sessão', 'Dernière session', 'Letzte Sitzung', '最終プレイ'],
    'Sin sesiones': ['No sessions yet', 'Sem sessões', 'Aucune session', 'Keine Sitzungen', 'プレイ履歴なし'],
    'Hoy': ['Today', 'Hoje', "Aujourd'hui", 'Heute', '今日'],
    'Ayer': ['Yesterday', 'Ontem', 'Hier', 'Gestern', '昨日'],

    // Empty search state
    'No se encontraron resultados': ['No results found', 'Nenhum resultado encontrado', 'Aucun résultat trouvé', 'Keine Ergebnisse gefunden', '結果が見つかりません'],
    'Prueba con otros términos de búsqueda, limpia los filtros o añade un ejecutable local.': [
      'Try different search terms, clear active filters, or add a local executable.',
      'Tente outros termos de busca, limpe os filtros ou adicione um executável local.',
      "Essayez d'autres termes, effacez les filtres ou ajoutez un exécutable local.",
      'Versuche andere Suchbegriffe, setze Filter zurück oder füge eine lokale Programmdatei hinzu.',
      '別の検索語を試すか、フィルターをクリアするか、ローカル実行ファイルを追加してください。',
    ],
    'Limpiar filtros': ['Clear filters', 'Limpar filtros', 'Effacer les filtres', 'Filter zurücksetzen', 'フィルターをクリア'],
    'Añadir ejecutable local': ['Add local executable', 'Adicionar executável local', 'Ajouter un exécutable local', 'Lokale Programmdatei hinzufügen', 'ローカル実行ファイルを追加'],

    // Filter Drawer
    'Cerrar filtros': ['Close filters', 'Fechar filtros', 'Fermer les filtres', 'Filter schließen', 'フィルターを閉じる'],
    'Limpiar': ['Clear', 'Limpar', 'Effacer', 'Zurücksetzen', 'クリア'],
    'Ordenar': ['Sort by', 'Ordenar', 'Trier par', 'Sortieren', '並び替え'],
    'Jugados recientemente': ['Recently played', 'Jogados recentemente', 'Joués récemment', 'Kürzlich gespielt', '最近プレイした順'],
    'Alfabético A-Z': ['Alphabetical A-Z', 'Alfabético A-Z', 'Alphabétique A-Z', 'Alphabetisch A-Z', '名前順 A-Z'],
    'Alfabético Z-A': ['Alphabetical Z-A', 'Alfabético Z-A', 'Alphabétique Z-A', 'Alphabetisch Z-A', '名前順 Z-A'],
    'Tiempo jugado': ['Playtime', 'Tempo jogado', 'Temps de jeu', 'Spielzeit', 'プレイ時間順'],
    'Local / Externo': ['Local / Custom', 'Local / Externo', 'Local / Externe', 'Lokal / Extern', 'ローカル / 外部'],

    // Installed Mods View
    'Lista de mods instalados': ['Installed mods list', 'Lista de mods instalados', 'Liste des mods installés', 'Liste installierter Mods', '導入済みMod一覧'],
    'Hay actualizaciones disponibles en Thunderstore': ['Updates available on Thunderstore', 'Há atualizações disponíveis no Thunderstore', 'Mises à jour disponibles sur Thunderstore', 'Updates auf Thunderstore verfügbar', 'Thunderstoreに更新があります'],
    'Actualizar todos': ['Update all', 'Atualizar todos', 'Tout mettre à jour', 'Alle aktualisieren', 'すべて更新'],
    'Actualizar desde Thunderstore': ['Update from Thunderstore', 'Atualizar do Thunderstore', 'Mettre à jour depuis Thunderstore', 'Von Thunderstore aktualisieren', 'Thunderstoreから更新'],
    'Buscar en Thunderstore': ['Browse Thunderstore', 'Buscar no Thunderstore', 'Parcourir Thunderstore', 'Thunderstore durchsuchen', 'Thunderstoreで探す'],
    'Buscar en mods instalados': ['Search installed mods', 'Buscar nos mods instalados', 'Rechercher dans les mods installés', 'Installierte Mods durchsuchen', '導入済みModを検索'],
    'Buscar en mods instalados...': ['Search installed mods...', 'Buscar nos mods instalados...', 'Rechercher parmi les mods installés...', 'Installierte Mods durchsuchen...', '導入済みModを検索...'],
    'Todos': ['All', 'Todos', 'Tous', 'Alle', 'すべて'],
    'Activos': ['Active', 'Ativos', 'Actifs', 'Aktiv', '有効'],
    'Desactivados': ['Disabled', 'Desativados', 'Désactivés', 'Deaktiviert', '無効'],
    'Con actualización': ['Update available', 'Com atualização', 'Mise à jour dispo', 'Mit Update', '更新あり'],
    'Activar todos': ['Enable all', 'Ativar todos', 'Tout activer', 'Alle aktivieren', 'すべて有効化'],
    'Desactivar todos': ['Disable all', 'Desativar todos', 'Tout désactiver', 'Alle deaktivieren', 'すべて無効化'],
    'Mod local': ['Local mod', 'Mod local', 'Mod local', 'Lokaler Mod', 'ローカルMod'],
    'Importa un archivo .zip, .7z, .rar o .dll desde tu PC': ['Import a .zip, .7z, .rar or .dll file from your PC', 'Importe um arquivo .zip, .7z, .rar ou .dll do seu PC', 'Importer un fichier .zip, .7z, .rar ou .dll depuis votre PC', 'Importiere eine .zip-, .7z-, .rar- oder .dll-Datei vom PC', 'PCから .zip、.7z、.rar または .dll をインポート'],
    'Actualizar': ['Update', 'Atualizar', 'Mettre à jour', 'Aktualisieren', '更新'],
    'Reinstalar': ['Reinstall', 'Reinstalar', 'Réinstaller', 'Neu installieren', '再インストール'],
    'Instalar': ['Install', 'Instalar', 'Installer', 'Installieren', 'インストール'],
    'Fijado': ['Pinned', 'Fixado', 'Épinglé', 'Angeheftet', 'ピン留め'],
    'Sin descripción': ['No description', 'Sem descrição', 'Aucune description', 'Keine Beschreibung', '説明なし'],

    // Thunderstore Online View
    'Catálogo de mods en Thunderstore': ['Thunderstore mod catalog', 'Catálogo de mods no Thunderstore', 'Catalogue de mods Thunderstore', 'Thunderstore-Mod-Katalog', 'Thunderstore Modカタログ'],
    'Cargando catálogo de Thunderstore...': ['Loading Thunderstore catalog...', 'Carregando catálogo do Thunderstore...', 'Chargement du catalogue Thunderstore...', 'Lade Thunderstore-Katalog...', 'Thunderstoreカタログを読み込み中...'],
    'Actualizar catálogo de Thunderstore': ['Refresh Thunderstore catalog', 'Atualizar catálogo do Thunderstore', 'Actualiser le catalogue Thunderstore', 'Thunderstore-Katalog aktualisieren', 'Thunderstoreカタログを更新'],
    'Explorar Mods Online (Thunderstore)': ['Browse Online Mods (Thunderstore)', 'Explorar Mods Online (Thunderstore)', 'Explorer les Mods en Ligne (Thunderstore)', 'Online-Mods durchsuchen (Thunderstore)', 'オンラインModを探す (Thunderstore)'],
    'Buscar mods en Thunderstore': ['Search mods on Thunderstore', 'Buscar mods no Thunderstore', 'Rechercher des mods sur Thunderstore', 'Mods auf Thunderstore suchen', 'ThunderstoreでModを検索'],
    'Buscar mods en Thunderstore (ej. BepInEx, Configurator...)': ['Search mods on Thunderstore (e.g. BepInEx, Configurator...)', 'Buscar mods no Thunderstore (ex. BepInEx, Configurator...)', 'Rechercher sur Thunderstore (ex. BepInEx, Configurator...)', 'Mods auf Thunderstore suchen (z.B. BepInEx...)', 'ThunderstoreでModを検索 (例: BepInEx)...'],
    'Más descargados': ['Most downloaded', 'Mais baixados', 'Plus téléchargés', 'Meistgeladen', 'ダウンロード順'],
    'Más valorados': ['Top rated', 'Mais avaliados', 'Mieux notés', 'Bestbewertet', '高評価順'],
    'Recientes': ['Recently updated', 'Recentes', 'Récents', 'Zuletzt aktualisiert', '更新順'],
    'Nombre A-Z': ['Name A-Z', 'Nome A-Z', 'Nom A-Z', 'Name A-Z', '名前順 A-Z'],
    'Todas las categorías': ['All categories', 'Todas as categorias', 'Toutes les catégories', 'Alle Kategorien', 'すべてのカテゴリ'],
    'Deprecados': ['Deprecated', 'Obsoletos', 'Obsolètes', 'Veraltet', '非推奨'],
    'Página anterior': ['Previous page', 'Página anterior', 'Page précédente', 'Vorherige Seite', '前のページ'],
    'Página siguiente': ['Next page', 'Próxima página', 'Page suivante', 'Nächste Seite', '次のページ'],
    'Detalles del Mod': ['Mod Details', 'Detalhes do Mod', 'Détails du Mod', 'Mod-Details', 'Mod詳細'],
    'Versiones / Info': ['Versions / Info', 'Versões / Info', 'Versions / Infos', 'Versionen / Info', 'バージョン / 詳細'],
    'Ver en Thunderstore': ['View on Thunderstore', 'Ver no Thunderstore', 'Voir sur Thunderstore', 'Auf Thunderstore ansehen', 'Thunderstoreで見る'],
    'Versiones disponibles': ['Available versions', 'Versões disponíveis', 'Versions disponibles', 'Verfügbare Versionen', '利用可能なバージョン'],
    'Vincular catálogo': ['Link catalog', 'Vincular catálogo', 'Lier le catalogue', 'Katalog verknüpfen', 'カタログを連携'],

    // Config Editor View
    'Editor de Configuración (BepInEx)': ['Configuration Editor (BepInEx)', 'Editor de Configuração (BepInEx)', 'Éditeur de Configuration (BepInEx)', 'Konfigurations-Editor (BepInEx)', '設定エディター (BepInEx)'],
    'Archivos de Config': ['Config Files', 'Arquivos de Config', 'Fichiers Config', 'Konfig-Dateien', '設定ファイル'],
    'Recargar archivos': ['Reload files', 'Recarregar arquivos', 'Recharger les fichiers', 'Dateien neu laden', 'ファイルを再読み込み'],
    'Abrir carpeta BepInEx/config': ['Open BepInEx/config folder', 'Abrir pasta BepInEx/config', 'Ouvrir le dossier BepInEx/config', 'BepInEx/config-Ordner öffnen', 'BepInEx/config フォルダを開く'],
    'Filtrar archivos...': ['Filter files...', 'Filtrar arquivos...', 'Filtrer les fichiers...', 'Dateien filtern...', 'ファイルを絞り込む...'],
    'Selecciona un archivo de configuración': ['Select a configuration file', 'Selecione um arquivo de configuração', 'Sélectionnez un fichier de configuration', 'Wähle eine Konfigurationsdatei', '設定ファイルを選択してください'],
    'Modo Texto Plano': ['Plain Text Mode', 'Modo Texto Puro', 'Mode Texte Brut', 'Klartext-Modus', 'テキストモード'],
    'Modo Visual': ['Visual Mode', 'Modo Visual', 'Mode Visuel', 'Visueller Modus', 'ビジュアルモード'],
    'Guardar cambios': ['Save changes', 'Salvar alterações', 'Enregistrer', 'Änderungen speichern', '変更を保存'],
    'Editor de Configuración BepInEx': ['BepInEx Configuration Editor', 'Editor de Configuração BepInEx', 'Éditeur de Configuration BepInEx', 'BepInEx Konfigurations-Editor', 'BepInEx 設定エディター'],
    'Los archivos .cfg aparecen aquí automáticamente tras instalar mods o iniciar el juego con mods por primera vez.': [
      '.cfg files appear here automatically after installing mods or launching the game modded for the first time.',
      'Os arquivos .cfg aparecem aqui automaticamente após instalar mods ou iniciar o jogo com mods pela primeira vez.',
      'Les fichiers .cfg apparaissent ici automatiquement après installation de mods ou premier lancement moddé.',
      '.cfg-Dateien erscheinen hier automatisch nach der Mod-Installation oder dem ersten Start mit Mods.',
      'Modの導入または初回Mod起動後に .cfg ファイルが自動的にここへ表示されます。',
    ],
    'Sin archivos .cfg aún': ['No .cfg files yet', 'Nenhum arquivo .cfg ainda', 'Aucun fichier .cfg pour le moment', 'Noch keine .cfg-Dateien', '.cfg ファイルはまだありません'],

    // Logs View
    'Registros de BepInEx y Consola': ['BepInEx & Console Logs', 'Registros do BepInEx e Console', 'Journaux BepInEx et Console', 'BepInEx- & Konsolenprotokolle', 'BepInEx・コンソールログ'],
    'BepInEx LogOutput.log (en vivo)': ['BepInEx LogOutput.log (live)', 'BepInEx LogOutput.log (ao vivo)', 'BepInEx LogOutput.log (en direct)', 'BepInEx LogOutput.log (live)', 'BepInEx LogOutput.log (ライブ)'],
    'Registros y consola': ['Logs & console', 'Registros e console', 'Journaux et console', 'Protokolle & Konsole', 'ログとコンソール'],
    '{name} (en vivo)': ['{name} (live)', '{name} (ao vivo)', '{name} (en direct)', '{name} (live)', '{name} (ライブ)'],
    'Consola del proceso (.exe)': ['Process console (.exe)', 'Console do processo (.exe)', 'Console du processus (.exe)', 'Prozesskonsole (.exe)', 'プロセスコンソール (.exe)'],
    'Salida de consola de registros': ['Log console output', 'Saída do console de registros', 'Sortie console des journaux', 'Protokoll-Konsolenausgabe', 'ログコンソール出力'],
    'Recargar registros': ['Reload logs', 'Recarregar registros', 'Recharger les journaux', 'Protokolle neu laden', 'ログを再読み込み'],
    'Copiar log': ['Copy log', 'Copiar log', 'Copier le journal', 'Log kopieren', 'ログをコピー'],
    'Abrir carpeta': ['Open folder', 'Abrir pasta', 'Ouvrir le dossier', 'Ordner öffnen', 'フォルダを開く'],

    // System / Proton / Doorstop View
    'Detectando entorno Linux...': ['Detecting Linux environment...', 'Detectando ambiente Linux...', "Détection de l'environnement Linux...", 'Erkenne Linux-Umgebung...', 'Linux環境を検出中...'],
    'Detectando entorno Windows...': ['Detecting Windows environment...', 'Detectando ambiente Windows...', "Détection de l'environnement Windows...", 'Erkenne Windows-Umgebung...', 'Windows環境を検出中...'],
    'Sistema Linux, Steam y Proton': ['Linux System, Steam & Proton', 'Sistema Linux, Steam e Proton', 'Système Linux, Steam et Proton', 'Linux-System, Steam & Proton', 'Linuxシステム・Steam・Proton'],
    'Sistema Windows, Steam y Doorstop': ['Windows System, Steam & Doorstop', 'Sistema Windows, Steam e Doorstop', 'Système Windows, Steam et Doorstop', 'Windows-System, Steam & Doorstop', 'Windowsシステム・Steam・Doorstop'],
    'Sistema Linux Detectado Automáticamente': ['Automatically Detected Linux System', 'Sistema Linux Detectado Automaticamente', 'Système Linux Détecté Automatiquement', 'Automatisch erkanntes Linux-System', '自動検出されたLinuxシステム'],
    'Sistema Windows Detectado Automáticamente': ['Automatically Detected Windows System', 'Sistema Windows Detectado Automaticamente', 'Système Windows Détecté Automatiquement', 'Automatisch erkanntes Windows-System', '自動検出されたWindowsシステム'],
    'AT Launcher adapta automáticamente sus rutas y ejecución tanto para juegos de Steam como para ejecutables locales independientes.': [
      'AT Launcher automatically adapts its paths and runtime for both Steam installations and standalone local executables.',
      'O AT Launcher adapta automaticamente seus caminhos e execução tanto para jogos da Steam quanto para executáveis locais independentes.',
      "AT Launcher adapte automatiquement ses chemins et son exécution pour les jeux Steam comme pour les exécutables locaux autonomes.",
      'AT Launcher passt Pfade und Ausführung automatisch sowohl für Steam-Spiele als auch für eigenständige lokale Programmdateien an.',
      'AT LauncherはSteamゲームとスタンドアロンのローカル実行ファイルの両方に合わせてパスと実行環境を自動調整します。',
    ],
    'AT Launcher detecta automáticamente Steam en el Registro de Windows y tus discos (C:\\, D:\\...) y ejecuta instalaciones locales .exe de forma directa.': [
      'AT Launcher automatically detects Steam in the Windows Registry and local drives (C:\\, D:\\...) and runs standalone .exe installations directly.',
      'O AT Launcher detecta automaticamente a Steam no Registro do Windows e em seus discos (C:\\, D:\\...) e executa instalações locais .exe diretamente.',
      'AT Launcher détecte automatiquement Steam dans le Registre Windows et vos disques (C:\\, D:\\...) et lance directement les exécutables .exe locaux.',
      'AT Launcher erkennt Steam automatisch in der Windows-Registrierung und auf Laufwerken (C:\\, D:\\...) und startet lokale .exe-Installationen direkt.',
      'AT LauncherはWindowsレジストリとドライブ (C:\\, D:\\...) からSteamを自動検出し、ローカルの .exe も直接起動します。',
    ],
    'Sistema Operativo': ['Operating System', 'Sistema Operacional', "Système d'exploitation", 'Betriebssystem', 'オペレーティングシステム'],
    'Kernel y Arquitectura': ['Kernel & Architecture', 'Kernel e Arquitetura', 'Noyau et Architecture', 'Kernel & Architektur', 'カーネルとアーキテクチャ'],
    'Build y Arquitectura': ['Build & Architecture', 'Build e Arquitetura', 'Build et Architecture', 'Build & Architektur', 'ビルドとアーキテクチャ'],
    'Escritorio y Servidor Gráfico': ['Desktop & Display Server', 'Ambiente Gráfico', 'Bureau et Serveur Graphique', 'Desktop & Display-Server', 'デスクトップ環境'],
    'Entorno de Escritorio': ['Desktop Environment', 'Ambiente de Área de Trabalho', 'Environnement de Bureau', 'Desktop-Umgebung', 'デスクトップ環境'],
    'Instalación de Steam': ['Steam Installation', 'Instalação da Steam', 'Installation Steam', 'Steam-Installation', 'Steamのインストール'],
    'Versiones de Proton detectadas': ['Detected Proton versions', 'Versões do Proton detectadas', 'Versions de Proton détectées', 'Erkannte Proton-Versionen', '検出されたProtonバージョン'],
    'Modo de ejecución en Windows': ['Windows execution mode', 'Modo de execução no Windows', "Mode d'exécution Windows", 'Windows-Ausführungsmodus', 'Windows実行モード'],
    'Carpeta de perfiles y prefijos AT Launcher': ['AT Launcher profiles & prefixes folder', 'Pasta de perfis e prefixos do AT Launcher', 'Dossier des profils et préfixes AT Launcher', 'AT Launcher Profil- & Präfix-Ordner', 'AT Launcher プロファイル保存先'],
    'Carpeta de datos y perfiles (%APPDATA%\\ATLauncher)': ['Data & profiles folder (%APPDATA%\\ATLauncher)', 'Pasta de dados e perfis (%APPDATA%\\ATLauncher)', 'Dossier de données et profils (%APPDATA%\\ATLauncher)', 'Daten- & Profilordner (%APPDATA%\\ATLauncher)', 'データとプロファイルの保存先 (%APPDATA%\\ATLauncher)'],
    'Diagnóstico de Proton y BepInEx (Juego Actual)': ['Proton & BepInEx Diagnostics (Current Game)', 'Diagnóstico do Proton e BepInEx (Jogo Atual)', 'Diagnostic Proton et BepInEx (Jeu Actuel)', 'Proton- & BepInEx-Diagnose (Aktuelles Spiel)', 'Proton・BepInEx 診断 (現在のゲーム)'],
    'Diagnóstico de Doorstop y BepInEx (Juego Actual)': ['Doorstop & BepInEx Diagnostics (Current Game)', 'Diagnóstico do Doorstop e BepInEx (Jogo Atual)', 'Diagnostic Doorstop et BepInEx (Jeu Actuel)', 'Doorstop- & BepInEx-Diagnose (Aktuelles Spiel)', 'Doorstop・BepInEx 診断 (現在のゲーム)'],
    'Verifica que Doorstop (winhttp.dll) y BepInEx estén listos para cargar mods en Linux (incluyendo prefijos aislados de ejecutables locales).': [
      'Verifies that Doorstop (winhttp.dll) and BepInEx are ready to load mods on Linux (including isolated prefixes for local executables).',
      'Verifica se o Doorstop (winhttp.dll) e o BepInEx estão prontos para carregar mods no Linux (incluindo prefixos isolados).',
      'Vérifie que Doorstop (winhttp.dll) et BepInEx sont prêts à charger les mods sous Linux (y compris dans les préfixes isolés).',
      'Prüft, ob Doorstop (winhttp.dll) und BepInEx bereit sind, Mods unter Linux zu laden (einschließlich isolierter Präfixe).',
      'Doorstop (winhttp.dll) と BepInEx がLinux上でModを読み込める状態か確認します。',
    ],
    'Verifica que Doorstop (winhttp.dll + doorstop_config.ini) y BepInEx estén listos para inyectar mods nativamente en Windows.': [
      'Verifies that Doorstop (winhttp.dll + doorstop_config.ini) and BepInEx are ready to load mods natively on Windows.',
      'Verifica se o Doorstop (winhttp.dll + doorstop_config.ini) e o BepInEx estão prontos para carregar mods nativamente no Windows.',
      'Vérifie que Doorstop (winhttp.dll + doorstop_config.ini) et BepInEx sont prêts à charger les mods nativement sous Windows.',
      'Prüft, ob Doorstop (winhttp.dll + doorstop_config.ini) und BepInEx bereit sind, Mods nativ unter Windows zu laden.',
      'Doorstop (winhttp.dll + doorstop_config.ini) と BepInEx がWindowsでネイティブにModを読み込めるか確認します。',
    ],
    'Juego y Ejecutable': ['Game & Executable', 'Jogo e Executável', 'Jeu et Exécutable', 'Spiel & Programmdatei', 'ゲームと実行ファイル'],
    'BepInExPack en perfil activo': ['BepInExPack in active profile', 'BepInExPack no perfil ativo', 'BepInExPack dans le profil actif', 'BepInExPack im aktiven Profil', '有効プロファイルのBepInExPack'],
    'Override Proton winhttp (user.reg)': ['Proton winhttp override (user.reg)', 'Override Proton winhttp (user.reg)', 'Override Proton winhttp (user.reg)', 'Proton winhttp-Override (user.reg)', 'Proton winhttp オーバーライド (user.reg)'],
    'Inyector Doorstop nativo (winhttp.dll)': ['Native Doorstop injector (winhttp.dll)', 'Injetor Doorstop nativo (winhttp.dll)', 'Injecteur Doorstop natif (winhttp.dll)', 'Nativer Doorstop-Injektor (winhttp.dll)', 'ネイティブ Doorstop インジェクター (winhttp.dll)'],
    'Aplicar Fix 1-Click': ['Apply 1-Click Fix', 'Aplicar Fix 1-Click', 'Appliquer Fix 1-Clic', '1-Klick-Fix anwenden', 'ワンクリック修復'],
    'Desplegar / Reparar 1-Click': ['1-Click Deploy / Repair', 'Implantar / Reparar 1-Click', 'Déployer / Réparer en 1-Clic', '1-Klick Bereitstellen / Reparieren', 'ワンクリック配置 / 修復'],
    'Quitar': ['Remove', 'Remover', 'Retirer', 'Entfernen', '解除'],
    'Opciones de lanzamiento e Integración': ['Launch Options & Desktop Integration', 'Opções de Inicialização e Integração', 'Options de lancement et Intégration', 'Startoptionen & Desktop-Integration', '起動オプションとデスクトップ統合'],
    'AT Launcher aplica automáticamente winhttp=native,builtin. Si lanzas manualmente desde Steam, puedes copiar esta línea:': [
      'AT Launcher configures winhttp=native,builtin automatically. If you launch manually through Steam, copy this launch option:',
      'O AT Launcher aplica winhttp=native,builtin automaticamente. Se iniciar manualmente pela Steam, copie esta linha:',
      'AT Launcher configure automatiquement winhttp=native,builtin. Si vous lancez manuellement depuis Steam, copiez cette ligne :',
      'AT Launcher setzt winhttp=native,builtin automatisch. Beim manuellen Start über Steam kannst du diese Startoption kopieren:',
      'AT Launcherは winhttp=native,builtin を自動設定します。Steamから手動起動する場合は以下をコピーしてください:',
    ],
    'En Windows, Doorstop (winhttp.dll) carga los mods automáticamente sin requerir parámetros extra. También puedes integrar AT Launcher con Windows:': [
      'On Windows, Doorstop (winhttp.dll) loads mods automatically without extra Steam parameters. You can also integrate AT Launcher with Windows:',
      'No Windows, o Doorstop (winhttp.dll) carrega os mods automaticamente sem parâmetros extras. Você também pode integrar o AT Launcher ao Windows:',
      'Sous Windows, Doorstop (winhttp.dll) charge automatiquement les mods sans paramètres supplémentaires. Vous pouvez aussi intégrer AT Launcher à Windows :',
      'Unter Windows lädt Doorstop (winhttp.dll) Mods automatisch ohne zusätzliche Parameter. Du kannst AT Launcher auch in Windows integrieren:',
      'Windowsでは Doorstop (winhttp.dll) が追加引数なしで自動的にModを読み込みます。Windowsへの統合も可能です:',
    ],
    'Steam → Propiedades del juego → General → Parámetros de lanzamiento': [
      'Steam → Game Properties → General → Launch Options',
      'Steam → Propriedades do jogo → Geral → Opções de inicialização',
      'Steam → Propriétés du jeu → Général → Options de lancement',
      'Steam → Spieleigenschaften → Allgemein → Startoptionen',
      'Steam → ゲームのプロパティ → 一般 → 起動オプション',
    ],
    'Integrar con el menú de aplicaciones y enlaces ror2mm://': [
      'Integrate with desktop app menu & ror2mm:// links',
      'Integrar ao menu de aplicativos e links ror2mm://',
      'Intégrer au menu des applications et aux liens ror2mm://',
      'In Anwendungsmenü & ror2mm://-Links integrieren',
      'アプリメニューと ror2mm:// リンクに統合',
    ],
    "Instala el acceso directo de AT Launcher y habilita el botón 'Install with Mod Manager' de thunderstore.io.": [
      "Installs the AT Launcher desktop shortcut and enables the 'Install with Mod Manager' button on thunderstore.io.",
      "Instala o atalho do AT Launcher e habilita o botão 'Install with Mod Manager' do thunderstore.io.",
      "Installe le raccourci AT Launcher et active le bouton 'Install with Mod Manager' sur thunderstore.io.",
      "Installiert die AT Launcher-Verknüpfung und aktiviert den Button 'Install with Mod Manager' auf thunderstore.io.",
      "AT Launcherのショートカットを作成し、thunderstore.io の 'Install with Mod Manager' ボタンを有効にします。",
    ],
    'Crear accesos directos en Menú Inicio / Escritorio y asociar enlaces ror2mm://': [
      'Create Start Menu / Desktop shortcuts & register ror2mm:// links',
      'Criar atalhos no Menu Iniciar / Área de Trabalho e associar links ror2mm://',
      'Créer des raccourcis Menu Démarrer / Bureau et associer les liens ror2mm://',
      'Startmenü- / Desktop-Verknüpfungen erstellen & ror2mm://-Links registrieren',
      'スタートメニュー / デスクトップにショートカットを作成し ror2mm:// を関連付け',
    ],
    'Crea AT Launcher.lnk en tu Menú Inicio y Escritorio con icono nativo y registra ror2mm:// en HKCU (sin permisos de Administrador).': [
      'Creates AT Launcher.lnk in your Start Menu and Desktop with a native icon and registers ror2mm:// under HKCU (no Administrator rights required).',
      'Cria AT Launcher.lnk no Menu Iniciar e Área de Trabalho com ícone nativo e registra ror2mm:// em HKCU (sem exigir Administrador).',
      'Crée AT Launcher.lnk dans le Menu Démarrer et sur le Bureau avec une icône native et enregistre ror2mm:// dans HKCU (sans droits Administrateur).',
      'Erstellt AT Launcher.lnk im Startmenü und auf dem Desktop mit nativem Icon und registriert ror2mm:// unter HKCU (ohne Administratorrechte).',
      '管理者権限なしでスタートメニューとデスクトップに AT Launcher.lnk を作成し、HKCU に ror2mm:// を登録します。',
    ],
    'Copiar': ['Copy', 'Copiar', 'Copier', 'Kopieren', 'コピー'],
    'Instalar integración': ['Install integration', 'Instalar integração', "Installer l'intégration", 'Integration installieren', '統合をインストール'],

    // Settings View
    'Ajustes y Compartir Perfil': ['Settings & Profile Sharing', 'Ajustes e Compartilhamento de Perfil', 'Paramètres et Partage de Profil', 'Einstellungen & Profil teilen', '設定とプロファイル共有'],
    'Quitar de biblioteca': ['Remove from library', 'Remover da biblioteca', 'Retirer de la bibliothèque', 'Aus Bibliothek entfernen', 'ライブラリから削除'],
    'Compartir e Importar Perfil (100% compatible con r2modman)': ['Share & Import Profile (100% r2modman compatible)', 'Compartilhar e Importar Perfil (100% compatível com r2modman)', 'Partager et Importer un Profil (100% compatible r2modman)', 'Profil teilen & importieren (100% r2modman-kompatibel)', 'プロファイルの共有・インポート (r2modman 100%互換)'],
    'Los códigos y archivos .r2z funcionan entre AT Launcher (Linux) y r2modman (Windows/Linux).': [
      'Profile codes and .r2z archives work seamlessly between AT Launcher (Linux/Windows) and r2modman.',
      'Os códigos e arquivos .r2z funcionam perfeitamente entre o AT Launcher e o r2modman.',
      'Les codes et fichiers .r2z fonctionnent entre AT Launcher et r2modman.',
      'Profilcodes und .r2z-Archive funktionieren nahtlos zwischen AT Launcher und r2modman.',
      'プロファイルコードと .r2z ファイルは AT Launcher と r2modman 間で完全に互換性があります。',
    ],
    'Los códigos y archivos .r2z son 100% compatibles entre AT Launcher (Windows/Linux) y r2modman.': [
      'Profile codes and .r2z archives are 100% compatible between AT Launcher (Windows/Linux) and r2modman.',
      'Os códigos e arquivos .r2z são 100% compatíveis entre o AT Launcher (Windows/Linux) e o r2modman.',
      'Les codes et fichiers .r2z sont 100 % compatibles entre AT Launcher (Windows/Linux) et r2modman.',
      'Profilcodes und .r2z-Archive sind zu 100 % kompatibel zwischen AT Launcher (Windows/Linux) und r2modman.',
      'プロファイルコードと .r2z ファイルは AT Launcher (Windows/Linux) と r2modman 間で100%互換です。',
    ],
    'Exportar perfil como código de Thunderstore': ['Export profile as Thunderstore code', 'Exportar perfil como código do Thunderstore', 'Exporter le profil en code Thunderstore', 'Profil als Thunderstore-Code exportieren', 'Thunderstoreコードとしてエクスポート'],
    'Sube tu lista de mods y configuraciones y genera un código compatible.': [
      'Uploads your mod list and config files to generate a shareable profile code.',
      'Envia sua lista de mods e configurações e gera um código compartilhável.',
      'Envoie votre liste de mods et configurations pour générer un code partageable.',
      'Lädt deine Mod-Liste und Konfigurationen hoch und erstellt einen teilbaren Code.',
      'Modリストと設定をアップロードして共有コードを生成します。',
    ],
    'Generar código': ['Generate code', 'Gerar código', 'Générer un code', 'Code generieren', 'コードを生成'],
    'Exportar perfil como archivo (.r2z)': ['Export profile as (.r2z) file', 'Exportar perfil como arquivo (.r2z)', 'Exporter le profil en fichier (.r2z)', 'Profil als (.r2z)-Datei exportieren', 'ファイル (.r2z) としてエクスポート'],
    'Guarda una copia local con mods y archivos de BepInEx/config.': [
      'Saves a local backup archive containing your mods and BepInEx/config files.',
      'Salva uma cópia local com seus mods e arquivos de BepInEx/config.',
      'Enregistre une copie locale avec vos mods et fichiers BepInEx/config.',
      'Speichert eine lokale Sicherung mit deinen Mods und BepInEx/config-Dateien.',
      'Modと BepInEx/config ファイルを含むローカルバックアップを保存します。',
    ],
    'Guardar .r2z': ['Save .r2z', 'Salvar .r2z', 'Enregistrer .r2z', '.r2z speichern', '.r2z を保存'],
    'Importar perfil desde código r2modman (ej. 0192a3b4-...)': [
      'Import profile from r2modman code (e.g. 0192a3b4-...)',
      'Importar perfil a partir de código r2modman (ex. 0192a3b4-...)',
      'Importer un profil depuis un code r2modman (ex. 0192a3b4-...)',
      'Profil über r2modman-Code importieren (z.B. 0192a3b4-...)',
      'r2modmanコードからプロファイルをインポート (例: 0192a3b4-...)',
    ],
    'Código de perfil (ej. 0192a3b4-...)': [
      'Profile code (e.g. 0192a3b4-...)',
      'Código do perfil (ex. 0192a3b4-...)',
      'Code de profil (ex. 0192a3b4-...)',
      'Profilcode (z.B. 0192a3b4-...)',
      'プロファイルコード (例: 0192a3b4-...)',
    ],
    'Compatible con r2modman en Windows o Linux': [
      'Compatible with r2modman on Windows and Linux',
      'Compatível com r2modman no Windows ou Linux',
      'Compatible avec r2modman sous Windows ou Linux',
      'Kompatibel mit r2modman unter Windows und Linux',
      'Windows / Linux の r2modman と互換',
    ],
    'Importar': ['Import', 'Importar', 'Importer', 'Importieren', 'インポート'],
    'Importar perfil desde archivo (.r2z)': ['Import profile from (.r2z) file', 'Importar perfil de arquivo (.r2z)', 'Importer un profil depuis un fichier (.r2z)', 'Profil aus (.r2z)-Datei importieren', 'ファイル (.r2z) からインポート'],
    'Importar desde archivo local (.r2z)': ['Import from local (.r2z) file', 'Importar de arquivo local (.r2z)', 'Importer depuis un fichier local (.r2z)', 'Aus lokaler (.r2z)-Datei importieren', 'ローカル (.r2z) ファイルからインポート'],
    'Importar perfil (compatible con r2modman)': ['Import profile (r2modman compatible)', 'Importar perfil (compatível com r2modman)', 'Importer un profil (compatible r2modman)', 'Profil importieren (r2modman-kompatibel)', 'プロファイルをインポート (r2modman互換)'],
    'Pega un código de Thunderstore / r2modman o importa un archivo .r2z.': [
      'Paste a Thunderstore / r2modman code or import a .r2z archive.',
      'Cole um código do Thunderstore / r2modman ou importe um arquivo .r2z.',
      'Collez un code Thunderstore / r2modman ou importez un fichier .r2z.',
      'Füge einen Thunderstore- / r2modman-Code ein oder importiere eine .r2z-Datei.',
      'Thunderstore / r2modman コードを貼り付けるか .r2z ファイルをインポートします。',
    ],
    'Crea un nuevo perfil a partir de un paquete .r2z.': [
      'Creates a new profile from a .r2z package.',
      'Cria um novo perfil a partir de um pacote .r2z.',
      'Crée un nouveau profil à partir d’un paquet .r2z.',
      'Erstellt ein neues Profil aus einem .r2z-Paket.',
      '.r2z パッケージから新しいプロファイルを作成します。',
    ],
    'Abrir .r2z': ['Open .r2z', 'Abrir .r2z', 'Ouvrir .r2z', '.r2z öffnen', '.r2z を開く'],
    'Opciones de Lanzamiento (Linux / Steam / Proton / Local)': [
      'Launch Options (Linux / Steam / Proton / Local)',
      'Opções de Inicialização (Linux / Steam / Proton / Local)',
      'Options de Lancement (Linux / Steam / Proton / Local)',
      'Startoptionen (Linux / Steam / Proton / Lokal)',
      '起動オプション (Linux / Steam / Proton / ローカル)',
    ],
    'Opciones de Lanzamiento (Windows / Steam / .exe Directo)': [
      'Launch Options (Windows / Steam / Direct .exe)',
      'Opções de Inicialização (Windows / Steam / .exe Direto)',
      'Options de Lancement (Windows / Steam / .exe Direct)',
      'Startoptionen (Windows / Steam / Direkt .exe)',
      '起動オプション (Windows / Steam / .exe 直接起動)',
    ],
    'Controla cómo AT Launcher inyecta BepInEx/Doorstop y ejecuta el juego.': [
      'Controls how AT Launcher configures BepInEx/Doorstop and launches the game.',
      'Controla como o AT Launcher configura o BepInEx/Doorstop e inicia o jogo.',
      'Contrôle la façon dont AT Launcher configure BepInEx/Doorstop et lance le jeu.',
      'Steuert, wie AT Launcher BepInEx/Doorstop einrichtet und das Spiel startet.',
      'AT Launcherが BepInEx/Doorstop を構成してゲームを起動する方法を設定します。',
    ],
    'Modo de lanzamiento': ['Launch mode', 'Modo de inicialização', 'Mode de lancement', 'Startmodus', '起動モード'],
    'Steam Híbrido evita avisos de parámetros; los ejecutables locales independientes se inician directamente con Proton o binario nativo.': [
      'Steam Hybrid avoids launch-parameter warnings; standalone local executables run directly via Proton or native binary.',
      'O modo Steam Híbrido evita avisos de parâmetros; executáveis locais independentes iniciam diretamente via Proton ou binário nativo.',
      'Steam Hybride évite les avertissements de paramètres ; les exécutables locaux autonomes se lancent directement via Proton ou en natif.',
      'Steam Hybrid vermeidet Startparameter-Warnungen; lokale Programmdateien starten direkt über Proton oder nativ.',
      'Steamハイブリッドは起動引数の警告を回避します。ローカル実行ファイルはProtonまたはネイティブで直接起動します。',
    ],
    'Steam Híbrido evita avisos de parámetros en Steam; las instalaciones locales ejecutan su .exe directamente.': [
      'Steam Hybrid avoids launch-parameter warnings in Steam; local installations run their .exe directly.',
      'O modo Steam Híbrido evita avisos de parâmetros na Steam; instalações locais executam o .exe diretamente.',
      'Steam Hybride évite les avertissements dans Steam ; les installations locales exécutent directement leur .exe.',
      'Steam Hybrid vermeidet Warnungen in Steam; lokale Installationen starten ihre .exe direkt.',
      'SteamハイブリッドはSteamの警告を回避し、ローカル環境では .exe を直接実行します。',
    ],
    'Steam Híbrido (Recomendado)': ['Steam Hybrid (Recommended)', 'Steam Híbrido (Recomendado)', 'Steam Hybride (Recommandé)', 'Steam Hybrid (Empfohlen)', 'Steam ハイブリッド (推奨)'],
    'Steam Directo': ['Steam Direct', 'Steam Direto', 'Steam Direct', 'Steam Direkt', 'Steam ダイレクト'],
    'Ejecutable Proton / Directo': ['Direct Proton / Executable', 'Executável Proton / Direto', 'Exécutable Proton / Direct', 'Proton / Direkt ausführbar', 'Proton / 直接実行'],
    'Directo Proton / Nativo (Local)': ['Direct Proton / Native (Local)', 'Proton Direto / Nativo (Local)', 'Proton Direct / Natif (Local)', 'Direkt Proton / Nativ (Lokal)', 'Proton / ネイティブ直接起動 (ローカル)'],
    'Ejecutable .exe Directo': ['Direct .exe Executable', 'Executável .exe Direto', 'Exécutable .exe Direct', 'Direkte .exe-Ausführung', '.exe 直接実行'],
    'Directo .exe (Local)': ['Direct .exe (Local)', 'Direto .exe (Local)', 'Direct .exe (Local)', 'Direkt .exe (Lokal)', '.exe 直接起動 (ローカル)'],
    'Versión de Proton preferida (ejecución directa / juegos locales)': [
      'Preferred Proton version (direct execution / local games)',
      'Versão preferida do Proton (execução direta / jogos locais)',
      'Version de Proton préférée (exécution directe / jeux locaux)',
      'Bevorzugte Proton-Version (Direktstart / lokale Spiele)',
      '優先するProtonバージョン (直接実行 / ローカルゲーム)',
    ],
    'Selecciona qué versión de Proton usar al lanzar ejecutables .exe sin pasar por Steam.': [
      'Choose which Proton build to use when running standalone .exe executables directly.',
      'Selecione qual versão do Proton usar ao iniciar executáveis .exe diretamente.',
      'Choisissez quelle version de Proton utiliser pour lancer directement des exécutables .exe.',
      'Wähle die Proton-Version für den direkten Start eigenständiger .exe-Dateien.',
      '.exe ファイルを直接実行する際に使用するProtonバージョンを選択します。',
    ],
    'Configurar automáticamente winhttp=native,builtin en Proton': ['Auto-configure winhttp=native,builtin in Proton', 'Configurar automaticamente winhttp=native,builtin no Proton', 'Configurer automatiquement winhttp=native,builtin dans Proton', 'winhttp=native,builtin automatisch in Proton setzen', 'Protonの winhttp=native,builtin を自動設定'],
    'Aplica el DLL override en pfx/user.reg para que Proton cargue Doorstop sin pasos manuales.': [
      'Writes the DLL override in pfx/user.reg so Proton loads Doorstop without manual setup.',
      'Aplica o override de DLL em pfx/user.reg para que o Proton carregue o Doorstop automaticamente.',
      'Applique l’override DLL dans pfx/user.reg pour que Proton charge Doorstop automatiquement.',
      'Setzt den DLL-Override in pfx/user.reg, damit Proton Doorstop ohne manuelle Schritte lädt.',
      'pfx/user.reg にDLLオーバーライドを設定し、Protonが自動でDoorstopを読み込むようにします。',
    ],
    'Mostrar consola externa de BepInEx (Wine)': ['Show external BepInEx console (Wine)', 'Mostrar console externo do BepInEx (Wine)', 'Afficher la console externe BepInEx (Wine)', 'Externe BepInEx-Konsole anzeigen (Wine)', 'BepInExの外部コンソールを表示 (Wine)'],
    'Mostrar consola externa de BepInEx (CMD)': ['Show external BepInEx console (CMD)', 'Mostrar console externo do BepInEx (CMD)', 'Afficher la console externe BepInEx (CMD)', 'Externe BepInEx-Konsole anzeigen (CMD)', 'BepInExの外部コンソールを表示 (CMD)'],
    'Oculta por defecto en Linux/Wayland para evitar pantallas negras, pérdida de foco o cierre accidental al cargar paquetes grandes (los registros siguen activos en Logs).': [
      'Hidden by default on Linux/Wayland to prevent black screens, focus loss, or accidental closes on large modpacks (live logs remain available in Logs).',
      'Oculto por padrão no Linux/Wayland para evitar telas pretas, perda de foco ou fechamento acidental (os registros continuam ativos em Logs).',
      'Masquée par défaut sous Linux/Wayland pour éviter les écrans noirs, pertes de focus ou fermetures accidentelles (les journaux restent actifs dans Journaux).',
      'Unter Linux/Wayland standardmäßig ausgeblendet, um schwarze Bildschirme oder Fokusverlust zu vermeiden (Protokolle bleiben unter Protokolle aktiv).',
      'Linux/Waylandでの暗転やフォーカス喪失を防ぐため既定で非表示です（ログは「ログ」画面で確認できます）。',
    ],
    'Oculta por defecto para iniciar limpio y evitar cierres accidentales al cargar paquetes grandes (los registros siguen activos en Logs).': [
      'Hidden by default for a clean startup and to prevent accidental console closes on large modpacks (live logs remain available in Logs).',
      'Oculto por padrão para iniciar limpo e evitar fechamentos acidentais (os registros continuam ativos em Logs).',
      'Masquée par défaut pour un démarrage propre et éviter les fermetures accidentelles (les journaux restent actifs dans Journaux).',
      'Standardmäßig ausgeblendet für einen sauberen Start ohne versehentliches Schließen (Protokolle bleiben aktiv).',
      'クリーンな起動と誤終了防止のため既定で非表示です（ログは「ログ」画面で確認できます）。',
    ],
    'Parámetros adicionales de lanzamiento (ej. -skipintro -windowed)': [
      'Extra launch arguments (e.g. -skipintro -windowed)',
      'Parâmetros adicionais de inicialização (ex. -skipintro -windowed)',
      'Arguments de lancement supplémentaires (ex. -skipintro -windowed)',
      'Zusätzliche Startparameter (z.B. -skipintro -windowed)',
      '追加の起動引数 (例: -skipintro -windowed)',
    ],
    'Slug de comunidad Thunderstore vinculada (ej. lethal-company, valheim)': [
      'Linked Thunderstore community slug (e.g. lethal-company, valheim)',
      'Slug da comunidade Thunderstore vinculada (ex. lethal-company, valheim)',
      'Slug de la communauté Thunderstore liée (ex. lethal-company, valheim)',
      'Verknüpfter Thunderstore-Community-Slug (z.B. lethal-company, valheim)',
      '連携するThunderstoreコミュニティスラッグ (例: lethal-company, valheim)',
    ],
    'Guardar': ['Save', 'Salvar', 'Enregistrer', 'Speichern', '保存'],
    'Vincular Mods': ['Link Mods', 'Vincular Mods', 'Lier les Mods', 'Mods verknüpfen', 'Mod連携'],
    'Carpetas, Ejecutable y Portadas': ['Folders, Executable & Covers', 'Pastas, Executável e Capas', 'Dossiers, Exécutable et Jaquettes', 'Ordner, Programmdatei & Cover', 'フォルダ・実行ファイル・カバー'],
    'Rutas del juego actual y personalización de portada y banner.': [
      'Current game paths and custom cover & banner artwork.',
      'Caminhos do jogo atual e personalização da capa e banner.',
      'Chemins du jeu actuel et personnalisation de la jaquette et bannière.',
      'Pfade des aktuellen Spiels sowie Anpassung von Cover und Banner.',
      '現在のゲームパスおよび カバー・バナーのカスタマイズ。',
    ],
    'Carpeta del juego': ['Game folder', 'Pasta do jogo', 'Dossier du jeu', 'Spielordner', 'ゲームフォルダ'],
    'Abrir carpeta del juego': ['Open game folder', 'Abrir pasta do jogo', 'Ouvrir le dossier du jeu', 'Spielordner öffnen', 'ゲームフォルダを開く'],
    'Cambiar': ['Change', 'Alterar', 'Modifier', 'Ändern', '変更'],
    'Ejecutable del juego (.exe / binario Linux)': ['Game executable (.exe / Linux binary)', 'Executável do jogo (.exe / binário Linux)', 'Exécutable du jeu (.exe / binaire Linux)', 'Spiel-Programmdatei (.exe / Linux-Binary)', 'ゲーム実行ファイル (.exe / Linuxバイナリ)'],
    'Ejecutable del juego (.exe)': ['Game executable (.exe)', 'Executável do jogo (.exe)', 'Exécutable du jeu (.exe)', 'Spiel-Programmdatei (.exe)', 'ゲーム実行ファイル (.exe)'],
    'Elegir ejecutable': ['Choose executable', 'Escolher executável', "Choisir l'exécutable", 'Programmdatei wählen', '実行ファイルを選択'],
    'Elegir archivo .exe': ['Choose .exe file', 'Escolher arquivo .exe', 'Choisir un fichier .exe', '.exe-Datei wählen', '.exe ファイルを選択'],
    'Portada y Banner promocional': ['Cover & Hero Banner', 'Capa e Banner', 'Jaquette et Bannière', 'Cover & Banner', 'カバーと バナー'],
    'Extraídos automáticamente o personalizables con cualquier imagen local.': [
      'Extracted automatically or customizable with any local image.',
      'Extraídos automaticamente ou personalizáveis com qualquer imagem local.',
      'Extraits automatiquement ou personnalisables avec une image locale.',
      'Automatisch extrahiert oder mit jedem lokalen Bild anpassbar.',
      '自動取得、または任意のローカル画像でカスタマイズ可能です。',
    ],
    'Carpeta del perfil activo': ['Active profile folder', 'Pasta do perfil ativo', 'Dossier du profil actif', 'Ordner des aktiven Profils', '有効プロファイルのフォルダ'],
    'Abrir carpeta del perfil activo': ['Open active profile folder', 'Abrir pasta do perfil ativo', 'Ouvrir le dossier du profil actif', 'Ordner des aktiven Profils öffnen', '有効プロファイルのフォルダを開く'],
    'Ruta del ejecutable de Steam': ['Steam executable path', 'Caminho do executável da Steam', "Chemin de l'exécutable Steam", 'Pfad zur Steam-Programmdatei', 'Steam実行ファイルのパス'],
    'Mantenimiento y Limpieza': ['Maintenance & Cleanup', 'Manutenção e Limpeza', 'Maintenance et Nettoyage', 'Wartung & Bereinigung', 'メンテナンスとクリーンアップ'],
    'Limpiar Doorstop de la carpeta del juego': ['Clean Doorstop from game folder', 'Limpar Doorstop da pasta do jogo', 'Nettoyer Doorstop du dossier du jeu', 'Doorstop aus Spielordner entfernen', 'ゲームフォルダからDoorstopを除去'],
    'Elimina winhttp.dll y doorstop_config.ini desplegados por AT Launcher, dejando el juego 100% vanilla.': [
      'Removes winhttp.dll and doorstop_config.ini deployed by AT Launcher, leaving the game folder 100% vanilla.',
      'Remove winhttp.dll e doorstop_config.ini implantados pelo AT Launcher, deixando o jogo 100% vanilla.',
      'Supprime winhttp.dll et doorstop_config.ini déployés par AT Launcher, laissant le jeu 100 % vanilla.',
      'Entfernt von AT Launcher bereitgestellte winhttp.dll und doorstop_config.ini (100 % Vanilla).',
      'AT Launcherが配置した winhttp.dll と doorstop_config.ini を削除し、100%バニラ状態に戻します。',
    ],
    'Limpiar carpeta': ['Clean folder', 'Limpar pasta', 'Nettoyer le dossier', 'Ordner bereinigen', 'フォルダを掃除'],
    'Vaciar caché de descargas e iconos': ['Clear download & icon cache', 'Limpar cache de downloads e ícones', 'Vider le cache des téléchargements et icônes', 'Download- & Icon-Cache leeren', 'ダウンロードとアイコンのキャッシュを削除'],
    'Libera espacio borrando los .zip en caché y listas de Thunderstore (no borra tus mods instalados).': [
      'Frees disk space by removing cached .zip archives and catalog lists (keeps all installed mods intact).',
      'Libera espaço apagando arquivos .zip em cache e listas do Thunderstore (não apaga seus mods instalados).',
      'Libère de l’espace en supprimant les .zip en cache et listes Thunderstore (conserve vos mods installés).',
      'Gibt Speicherplatz frei durch Löschen zwischengespeicherter .zip-Dateien (installierte Mods bleiben erhalten).',
      'キャッシュされた .zip とカタログ一覧を削除して空き容量を確保します（導入済みModは消えません）。',
    ],
    'Vaciar caché': ['Clear cache', 'Limpar cache', 'Vider le cache', 'Cache leeren', 'キャッシュ削除'],

    // Add Game Modal
    'Cerrar modal': ['Close modal', 'Fechar janela', 'Fermer la fenêtre', 'Fenster schließen', '閉じる'],
    'Añadir juego a Biblioteca': ['Add game to Library', 'Adicionar jogo à Biblioteca', 'Ajouter un jeu à la Bibliothèque', 'Spiel zur Bibliothek hinzufügen', 'ライブラリにゲームを追加'],
    'Juego Local / Ejecutable': ['Local Game / Executable', 'Jogo Local / Executável', 'Jeu Local / Exécutable', 'Lokales Spiel / Programmdatei', 'ローカルゲーム / 実行ファイル'],
    'Catálogo Steam / Thunderstore': ['Steam / Thunderstore Catalog', 'Catálogo Steam / Thunderstore', 'Catalogue Steam / Thunderstore', 'Steam- / Thunderstore-Katalog', 'Steam / Thunderstore カタログ'],
    'Ejecutable o carpeta del juego (.exe o Linux nativo)': [
      'Game executable or folder (.exe or native Linux binary)',
      'Executável ou pasta do jogo (.exe ou Linux nativo)',
      'Exécutable ou dossier du jeu (.exe ou binaire Linux natif)',
      'Programmdatei oder Spielordner (.exe oder natives Linux-Binary)',
      'ゲームの実行ファイルまたはフォルダ (.exe または Linuxネイティブ)',
    ],
    'Ejecutable (.exe) o carpeta del juego en Windows': [
      'Windows game executable (.exe) or installation folder',
      'Executável (.exe) ou pasta do jogo no Windows',
      'Exécutable (.exe) ou dossier du jeu sous Windows',
      'Windows-Programmdatei (.exe) oder Spielordner',
      'Windowsのゲーム実行ファイル (.exe) またはフォルダ',
    ],
    'C:\\Juegos\\MiJuego\\Game.exe o carpeta del juego': [
      'C:\\Games\\MyGame\\Game.exe or game folder',
      'C:\\Jogos\\MeuJogo\\Game.exe ou pasta do jogo',
      'C:\\Jeux\\MonJeu\\Game.exe ou dossier du jeu',
      'C:\\Spiele\\MeinSpiel\\Game.exe oder Spielordner',
      'C:\\Games\\MyGame\\Game.exe またはゲームフォルダ',
    ],
    'Ejecuta instalaciones portables, independientes o locales directamente mediante Proton o binario nativo con soporte completo de mods BepInEx/Thunderstore y portadas automáticas.': [
      'Run standalone, portable, or custom local installations directly via Proton or native Linux binary with full BepInEx/Thunderstore mod support and automatic cover art.',
      'Execute instalações portáteis, independentes ou locais diretamente via Proton ou binário nativo com suporte completo a mods BepInEx/Thunderstore e capas automáticas.',
      'Lancez des installations portables, autonomes ou locales directement via Proton ou binaire natif avec support complet des mods BepInEx/Thunderstore et jaquettes automatiques.',
      'Starte portable oder lokale Installationen direkt über Proton oder nativ unter Linux mit voller BepInEx/Thunderstore-Mod-Unterstützung und automatischen Covern.',
      'ポータブル版やローカルのゲームをProtonまたはネイティブバイナリで直接起動し、BepInEx/ThunderstoreのModと自動カバー取得を利用できます。',
    ],
    'Añade cualquier instalación portable o ejecutable local (.exe) con soporte completo de mods BepInEx/Thunderstore y extracción automática de portadas.': [
      'Add any standalone, portable, or custom local executable (.exe) with full BepInEx/Thunderstore mod support and automatic cover extraction.',
      'Adicione qualquer instalação portátil ou executável local (.exe) com suporte completo a mods BepInEx/Thunderstore e extração automática de capas.',
      'Ajoutez toute installation portable ou exécutable local (.exe) avec support complet des mods BepInEx/Thunderstore et extraction automatique des jaquettes.',
      'Füge jede portable Installation oder lokale .exe-Datei mit voller BepInEx/Thunderstore-Mod-Unterstützung und automatischer Cover-Extraktion hinzu.',
      'ポータブル版やローカルの .exe を追加し、BepInEx/ThunderstoreのModと自動カバー取得を利用できます。',
    ],
    'Elegir .exe / binario': ['Choose .exe / binary', 'Escolher .exe / binário', 'Choisir .exe / binaire', '.exe / Binärdatei wählen', '.exe / バイナリを選択'],
    'Elegir .exe': ['Choose .exe', 'Escolher .exe', 'Choisir .exe', '.exe wählen', '.exe を選択'],
    'Carpeta': ['Folder', 'Pasta', 'Dossier', 'Ordner', 'フォルダ'],
    'Buscar comunidad en Thunderstore': ['Search community on Thunderstore', 'Buscar comunidade no Thunderstore', 'Rechercher une communauté Thunderstore', 'Community auf Thunderstore suchen', 'Thunderstoreのコミュニティを検索'],
    'Ej. lethal-company, riskofrain2, valheim, balatro...': [
      'e.g. lethal-company, riskofrain2, valheim, balatro...',
      'Ex. lethal-company, riskofrain2, valheim, balatro...',
      'Ex. lethal-company, riskofrain2, valheim, balatro...',
      'z.B. lethal-company, riskofrain2, valheim, balatro...',
      '例: lethal-company, riskofrain2, valheim, balatro...',
    ],
    'Encuentra cualquier juego en thunderstore.io o haz clic en uno popular para rellenar sus datos y portada automáticamente.': [
      'Find any game on thunderstore.io or click a popular community chip to auto-fill its metadata and cover art.',
      'Encontre qualquer jogo no thunderstore.io ou clique em um popular para preencher seus dados e capa automaticamente.',
      'Trouvez un jeu sur thunderstore.io ou cliquez sur un jeu populaire pour remplir automatiquement ses infos et sa jaquette.',
      'Suche ein Spiel auf thunderstore.io oder klicke auf einen Vorschlag, um Daten und Cover automatisch auszufüllen.',
      'thunderstore.io でゲームを検索するか人気タイトルをクリックして情報とカバーを自動入力します。',
    ],
    'Buscar': ['Search', 'Buscar', 'Rechercher', 'Suchen', '検索'],
    'Vista previa Portada': ['Cover Preview', 'Prévia da Capa', 'Aperçu Jaquette', 'Cover-Vorschau', 'カバープレビュー'],
    'Local • Proton': ['Local • Proton', 'Local • Proton', 'Local • Proton', 'Lokal • Proton', 'ローカル • Proton'],
    'Local • Win64': ['Local • Win64', 'Local • Win64', 'Local • Win64', 'Lokal • Win64', 'ローカル • Win64'],
    'Portada personalizada': ['Custom cover', 'Capa personalizada', 'Jaquette personnalisée', 'Eigenes Cover', 'カスタムカバー'],
    'Datos del juego': ['Game details', 'Dados do jogo', 'Données du jeu', 'Spieldaten', 'ゲーム情報'],
    'Nombre visible (ej. Lethal Company)': ['Display name (e.g. Lethal Company)', 'Nome visível (ex. Lethal Company)', 'Nom affiché (ex. Lethal Company)', 'Anzeigename (z.B. Lethal Company)', '表示名 (例: Lethal Company)'],
    'Slug de Thunderstore para mods (opcional, ej. lethal-company)': [
      'Thunderstore community slug for mods (optional, e.g. lethal-company)',
      'Slug do Thunderstore para mods (opcional, ex. lethal-company)',
      'Slug Thunderstore pour les mods (optionnel, ex. lethal-company)',
      'Thunderstore-Slug für Mods (optional, z.B. lethal-company)',
      'Mod用のThunderstoreスラッグ (任意、例: lethal-company)',
    ],
    'ID de Steam para extraer portada oficial (automático)': [
      'Steam AppID for official cover extraction (auto-filled)',
      'ID da Steam para extrair capa oficial (automático)',
      'ID Steam pour extraire la jaquette officielle (auto)',
      'Steam-AppID für offizielles Cover (automatisch)',
      '公式カバー取得用のSteam AppID (自動入力)',
    ],
    'Ejecutar con': ['Run with', 'Executar com', 'Exécuter avec', 'Ausführen mit', '実行環境'],
    '✓ Prefijo Proton aislado automático • Ejecución directa • Portada y Banner automáticos': [
      '✓ Automatic isolated Proton prefix • Direct execution • Auto Cover & Banner',
      '✓ Prefixo Proton isolado automático • Execução direta • Capa e Banner automáticos',
      '✓ Préfixe Proton isolé automatique • Exécution directe • Jaquette et Bannière auto',
      '✓ Automatisches isoliertes Proton-Präfix • Direktstart • Auto Cover & Banner',
      '✓ 自動分離Protonプレフィックス • 直接起動 • カバーとバナー自動取得',
    ],
    '✓ Ejecución directa nativa (.exe) • Portada y Banner automáticos': [
      '✓ Direct native (.exe) execution • Automatic Cover & Banner',
      '✓ Execução direta nativa (.exe) • Capa e Banner automáticos',
      '✓ Exécution directe native (.exe) • Jaquette et Bannière automatiques',
      '✓ Direkte native (.exe)-Ausführung • Automatisches Cover & Banner',
      '✓ ネイティブ (.exe) 直接起動 • カバーとバナー自動取得',
    ],
    '✓ Conecta cualquier comunidad de Thunderstore con su portada oficial y banner': [
      '✓ Links any Thunderstore community with its official cover and banner',
      '✓ Conecta qualquer comunidade do Thunderstore com sua capa oficial e banner',
      '✓ Relie toute communauté Thunderstore avec sa jaquette officielle et bannière',
      '✓ Verknüpft jede Thunderstore-Community mit offiziellem Cover und Banner',
      '✓ 任意のThunderstoreコミュニティを公式 カバーおよび バナーと連携します',
    ],
    'Guardar y Añadir Juego': ['Save & Add Game', 'Salvar e Adicionar Jogo', 'Enregistrer et Ajouter', 'Speichern & Hinzufügen', '保存して追加'],

    // Profiles Modal
    'Cerrar perfiles': ['Close profiles', 'Fechar perfis', 'Fermer les profils', 'Profile schließen', 'プロファイルを閉じる'],
    'Perfiles disponibles': ['Available profiles', 'Perfis disponíveis', 'Profils disponibles', 'Verfügbare Profile', '利用可能なプロファイル'],
    'Cada perfil tiene sus propios mods y archivos de configuración aislados.': [
      'Each profile has its own isolated mods and configuration files.',
      'Cada perfil possui seus próprios mods e arquivos de configuração isolados.',
      'Chaque profil possède ses propres mods et fichiers de configuration isolés.',
      'Jedes Profil hat seine eigenen isolierten Mods und Konfigurationsdateien.',
      '各プロファイルは独立したModと設定ファイルを持ちます。',
    ],
    'Crear nuevo perfil': ['Create new profile', 'Criar novo perfil', 'Créer un nouveau profil', 'Neues Profil erstellen', '新規プロファイル作成'],
    'Nombre del nuevo perfil': ['New profile name', 'Nome do novo perfil', 'Nom du nouveau profil', 'Name des neuen Profils', '新しいプロファイル名'],
    'Crear': ['Create', 'Criar', 'Créer', 'Erstellen', '作成'],
    'Importar código': ['Import code', 'Importar código', 'Importer le code', 'Code importieren', 'コードをインポート'],
    'Seleccionar .r2z': ['Select .r2z', 'Selecionar .r2z', 'Sélectionner .r2z', '.r2z auswählen', '.r2z を選択'],
    'Perfil activo actual': ['Current active profile', 'Perfil ativo atual', 'Profil actif actuel', 'Aktuelles aktives Profil', '現在有効なプロファイル'],
    'Perfil aislado': ['Isolated profile', 'Perfil isolado', 'Profil isolé', 'Isoliertes Profil', '独立プロファイル'],
    'ACTIVO': ['ACTIVE', 'ATIVO', 'ACTIF', 'AKTIV', '有効'],
    'PENDIENTE': ['PENDING', 'PENDENTE', 'EN ATTENTE', 'AUSSTEHEND', '未設定'],
    'Usar': ['Use', 'Usar', 'Utiliser', 'Nutzen', '使用'],

    // Info Modal & Language Selector
    'Cerrar información': ['Close about dialog', 'Fechar informações', 'Fermer les informations', 'Info schließen', '情報を閉じる'],
    'Cerrar notificación': ['Dismiss notification', 'Fechar notificação', 'Fermer la notification', 'Benachrichtigung schließen', '通知を閉じる'],
    'Entorno': ['Environment', 'Ambiente', 'Environnement', 'Umgebung', '環境'],
    'Idioma': ['Language', 'Idioma', 'Langue', 'Sprache', '言語'],
    'Idioma de la interfaz': ['Interface language', 'Idioma da interface', "Langue de l'interface", 'Sprache der Oberfläche', 'インターフェース言語'],
    'Cambia el idioma de AT Launcher en tiempo real.': [
      'Change AT Launcher display language in real time.',
      'Altere o idioma do AT Launcher em tempo real.',
      "Changez la langue d'AT Launcher en temps réel.",
      'Ändere die Anzeigesprache von AT Launcher in Echtzeit.',
      'AT Launcherの表示言語をリアルタイムに切り替えます。',
    ],
    'Procesando...': ['Processing...', 'Processando...', 'Traitement...', 'Verarbeite...', '処理中...'],

    // Dynamic JS Templates
    '{game} • Perfil: {profile}{extra}': ['{game} • Profile: {profile}{extra}', '{game} • Perfil: {profile}{extra}', '{game} • Profil : {profile}{extra}', '{game} • Profil: {profile}{extra}', '{game} • プロファイル: {profile}{extra}'],
    ' • Ejecutable Local': [' • Local Executable', ' • Executável Local', ' • Exécutable Local', ' • Lokale Programmdatei', ' • ローカル実行ファイル'],
    '{n} mods ({active} activos) • Perfil: {profile}': [
      '{n} mods ({active} active) • Profile: {profile}',
      '{n} mods ({active} ativos) • Perfil: {profile}',
      '{n} mods ({active} actifs) • Profil : {profile}',
      '{n} Mods ({active} aktiv) • Profil: {profile}',
      '{n} 個のMod ({active} 有効) • プロファイル: {profile}',
    ],
    '{total} mods instalados ({active} activos, {inactive} desactivados)': [
      '{total} installed mods ({active} active, {inactive} disabled)',
      '{total} mods instalados ({active} ativos, {inactive} desativados)',
      '{total} mods installés ({active} actifs, {inactive} désactivés)',
      '{total} Mods installiert ({active} aktiv, {inactive} deaktiviert)',
      '導入済みMod {total} 個 (有効 {active} / 無効 {inactive})',
    ],
    'Aún no hay mods instalados en este perfil': [
      'No mods installed in this profile yet',
      'Ainda não há mods instalados neste perfil',
      'Aucun mod installé dans ce profil pour le moment',
      'Noch keine Mods in diesem Profil installiert',
      'このプロファイルにはまだModがありません',
    ],
    'Ningún mod coincide con el filtro actual': [
      'No mods match the current filter',
      'Nenhum mod corresponde ao filtro atual',
      'Aucun mod ne correspond au filtre actuel',
      'Kein Mod entspricht dem aktuellen Filter',
      '現在のフィルターに一致するModがありません',
    ],
    'por {author}': ['by {author}', 'por {author}', 'par {author}', 'von {author}', '作者: {author}'],
    'Mostrando {start}–{end} de {total} mods disponibles en Thunderstore': [
      'Showing {start}–{end} of {total} mods available on Thunderstore',
      'Mostrando {start}–{end} de {total} mods disponíveis no Thunderstore',
      'Affichage de {start}–{end} sur {total} mods disponibles sur Thunderstore',
      'Zeige {start}–{end} von {total} verfügbaren Mods auf Thunderstore',
      'Thunderstoreの {total} 件中 {start}–{end} 件を表示中',
    ],
    'Mods online': ['Online mods', 'Mods online', 'Mods en ligne', 'Online-Mods', 'オンラインMod'],
    'Explorar mods online': ['Browse online mods', 'Explorar mods online', 'Explorer les mods en ligne', 'Online-Mods durchsuchen', 'オンラインModを探す'],
    'Buscar mods online': ['Search online mods', 'Buscar mods online', 'Rechercher des mods en ligne', 'Online-Mods suchen', 'オンラインModを検索'],
    'Buscar mods online (ej. BepInEx, Configurator...)': ['Search online mods (e.g. BepInEx, Configurator...)', 'Buscar mods online (ex. BepInEx, Configurator...)', 'Rechercher des mods (ex. BepInEx, Configurator...)', 'Online-Mods suchen (z.B. BepInEx...)', 'オンラインModを検索 (例: BepInEx)...'],
    'Cargando catálogo de mods...': ['Loading mod catalog...', 'Carregando catálogo de mods...', 'Chargement du catalogue de mods...', 'Lade Mod-Katalog...', 'Modカタログを読み込み中...'],
    'Catálogo de mods online': ['Online mod catalog', 'Catálogo de mods online', 'Catalogue de mods en ligne', 'Online-Mod-Katalog', 'オンラインModカタログ'],
    'Fuente de mods': ['Mod source', 'Fonte de mods', 'Source des mods', 'Mod-Quelle', 'Modの提供元'],
    'Mostrando {start}–{end} de {total} mods en {source}': [
      'Showing {start}–{end} of {total} mods on {source}',
      'Mostrando {start}–{end} de {total} mods em {source}',
      'Affichage de {start}–{end} sur {total} mods sur {source}',
      'Zeige {start}–{end} von {total} Mods auf {source}',
      '{source} の {total} 件中 {start}–{end} 件を表示中',
    ],
    'Consultando {source}...': ['Querying {source}...', 'Consultando {source}...', 'Consultation de {source}...', 'Frage {source} ab...', '{source} に問い合わせ中...'],
    'Cargando mods de {game} desde {source}...': ['Loading {game} mods from {source}...', 'Carregando mods de {game} de {source}...', 'Chargement des mods de {game} depuis {source}...', 'Lade {game}-Mods von {source}...', '{source} から {game} のModを読み込み中...'],
    'Error al conectar con {source}': ['Could not connect to {source}', 'Erro ao conectar com {source}', 'Impossible de se connecter à {source}', 'Verbindung zu {source} fehlgeschlagen', '{source} に接続できませんでした'],
    'Error al conectar con Thunderstore': ['Could not connect to Thunderstore', 'Erro ao conectar com o Thunderstore', 'Impossible de se connecter à Thunderstore', 'Verbindung zu Thunderstore fehlgeschlagen', 'Thunderstore に接続できませんでした'],
    'Sin conexión': ['Offline', 'Sem conexão', 'Hors ligne', 'Offline', 'オフライン'],
    'Conexión': ['Connection', 'Conexão', 'Connexion', 'Verbindung', '接続'],
    'Reintentar': ['Retry', 'Tentar novamente', 'Réessayer', 'Erneut versuchen', '再試行'],
    'Ver mods instalados': ['See installed mods', 'Ver mods instalados', 'Voir les mods installés', 'Installierte Mods anzeigen', 'インストール済みのMODを見る'],
    'Modo sin conexión': ['Offline mode', 'Modo offline', 'Mode hors ligne', 'Offline-Modus', 'オフラインモード'],
    'Modo sin conexión activado': ['Offline mode is on', 'Modo offline ativado', 'Mode hors ligne activé', 'Offline-Modus ist an', 'オフラインモードがオンです'],
    'Modo sin conexión activado.': ['Offline mode is on.', 'Modo offline ativado.', 'Mode hors ligne activé.', 'Offline-Modus ist an.', 'オフラインモードをオンにしました。'],
    'Modo sin conexión desactivado.': ['Offline mode is off.', 'Modo offline desativado.', 'Mode hors ligne désactivé.', 'Offline-Modus ist aus.', 'オフラインモードをオフにしました。'],
    'Desactivar modo sin conexión': ['Turn off offline mode', 'Desativar modo offline', 'Désactiver le mode hors ligne', 'Offline-Modus ausschalten', 'オフラインモードをオフにする'],
    'No hay conexión a internet': ['No internet connection', 'Sem conexão com a internet', 'Pas de connexion internet', 'Keine Internetverbindung', 'インターネットに接続されていません'],
    'Sigue sin haber conexión a internet.': ['Still no internet connection.', 'Ainda sem conexão com a internet.', 'Toujours pas de connexion internet.', 'Immer noch keine Internetverbindung.', 'まだインターネットに接続されていません。'],
    'Conexión recuperada.': ['Back online.', 'Conexão restabelecida.', 'Connexion rétablie.', 'Wieder online.', '接続が回復しました。'],
    'Para instalar hace falta internet': ['Installing needs an internet connection', 'Instalar requer internet', 'L\'installation nécessite internet', 'Zum Installieren wird Internet benötigt', 'インストールにはインターネット接続が必要です'],
    'Sin conexión a internet: puedes jugar y gestionar tus mods instalados.': ['No internet connection: you can still play and manage your installed mods.', 'Sem conexão com a internet: você pode jogar e gerenciar seus mods instalados.', 'Pas de connexion internet : vous pouvez jouer et gérer vos mods installés.', 'Keine Internetverbindung: Du kannst spielen und deine installierten Mods verwalten.', 'インターネットに接続されていません：プレイとインストール済みMODの管理はできます。'],
    'Modo sin conexión activado: AT Launcher no se conecta a internet.': ['Offline mode is on: AT Launcher does not connect to the internet.', 'Modo offline ativado: o AT Launcher não se conecta à internet.', 'Mode hors ligne activé : AT Launcher ne se connecte pas à internet.', 'Offline-Modus ist an: AT Launcher verbindet sich nicht mit dem Internet.', 'オフラインモードがオンです：AT Launcher はインターネットに接続しません。'],
    'Para ver y descargar mods de {source} hace falta internet. Mientras tanto puedes jugar, usar tus mods instalados, cambiar de perfil y editar configuraciones.': ['Browsing and downloading mods from {source} needs an internet connection. Meanwhile you can play, use your installed mods, switch profiles and edit configs.', 'Ver e baixar mods de {source} requer internet. Enquanto isso, você pode jogar, usar seus mods instalados, trocar de perfil e editar configurações.', 'Parcourir et télécharger des mods depuis {source} nécessite internet. En attendant, vous pouvez jouer, utiliser vos mods installés, changer de profil et modifier les configurations.', 'Zum Durchsuchen und Herunterladen von Mods von {source} wird Internet benötigt. Bis dahin kannst du spielen, deine installierten Mods nutzen, Profile wechseln und Konfigurationen bearbeiten.', '{source} のMODの閲覧とダウンロードにはインターネット接続が必要です。その間もプレイ、インストール済みMODの使用、プロファイルの切り替え、設定の編集ができます。'],
    'Sin conexión: lista guardada el {date}. Para instalar mods hace falta internet.': ['Offline: list saved on {date}. Installing mods needs an internet connection.', 'Sem conexão: lista salva em {date}. Instalar mods requer internet.', 'Hors ligne : liste enregistrée le {date}. Installer des mods nécessite internet.', 'Offline: Liste vom {date}. Zum Installieren von Mods wird Internet benötigt.', 'オフライン：{date} に保存したリストです。MODのインストールにはインターネット接続が必要です。'],
    'Sin internet puedes seguir jugando y gestionando los mods instalados.': ['Without internet you can still play and manage your installed mods.', 'Sem internet você ainda pode jogar e gerenciar os mods instalados.', 'Sans internet, vous pouvez toujours jouer et gérer les mods installés.', 'Ohne Internet kannst du weiterhin spielen und installierte Mods verwalten.', 'インターネットがなくても、プレイとインストール済みMODの管理はできます。'],
    'AT Launcher no se conectará a internet: no buscará mods, portadas ni actualizaciones.': ['AT Launcher will not connect to the internet: no mod lists, covers or update checks.', 'O AT Launcher não se conectará à internet: sem listas de mods, capas ou verificação de atualizações.', 'AT Launcher ne se connectera pas à internet : pas de listes de mods, de jaquettes ni de mises à jour.', 'AT Launcher verbindet sich nicht mit dem Internet: keine Mod-Listen, Cover oder Update-Prüfungen.', 'AT Launcher はインターネットに接続しません：MODリスト、カバー画像、更新の確認は行いません。'],
    'Modo sin conexión activado: AT Launcher no se conecta a internet. Desactívalo en Ajustes para descargar mods.': ['Offline mode is on: AT Launcher does not connect to the internet. Turn it off in Settings to download mods.', 'Modo offline ativado: o AT Launcher não se conecta à internet. Desative-o em Configurações para baixar mods.', 'Mode hors ligne activé : AT Launcher ne se connecte pas à internet. Désactivez-le dans les Paramètres pour télécharger des mods.', 'Offline-Modus ist an: AT Launcher verbindet sich nicht mit dem Internet. Schalte ihn in den Einstellungen aus, um Mods herunterzuladen.', 'オフラインモードがオンです：AT Launcher はインターネットに接続しません。MODをダウンロードするには設定でオフにしてください。'],
    'Sin conexión a internet. Puedes jugar y gestionar tus mods instalados; para descargar mods hace falta conexión.': ['No internet connection. You can play and manage your installed mods; downloading mods needs a connection.', 'Sem conexão com a internet. Você pode jogar e gerenciar seus mods instalados; baixar mods requer conexão.', 'Pas de connexion internet. Vous pouvez jouer et gérer vos mods installés ; télécharger des mods nécessite une connexion.', 'Keine Internetverbindung. Du kannst spielen und deine installierten Mods verwalten; zum Herunterladen von Mods wird eine Verbindung benötigt.', 'インターネットに接続されていません。プレイとインストール済みMODの管理はできます。MODのダウンロードには接続が必要です。'],
    '{name} en perfil activo': ['{name} in active profile', '{name} no perfil ativo', '{name} dans le profil actif', '{name} im aktiven Profil', 'アクティブなプロファイルの {name}'],
    'Override Proton {dlls} (user.reg)': ['Proton {dlls} override (user.reg)', 'Override Proton {dlls} (user.reg)', 'Override Proton {dlls} (user.reg)', 'Proton-{dlls}-Override (user.reg)', 'Proton {dlls} オーバーライド (user.reg)'],
    'AT Launcher aplica automáticamente {dlls}=native,builtin y le indica a {loader} la carpeta del perfil. Inicia el juego desde AT Launcher para usar tus mods; esta línea solo activa el override:': ['AT Launcher sets {dlls}=native,builtin automatically and points {loader} at the profile folder. Start the game from AT Launcher to use your mods; this line only turns on the override:', 'O AT Launcher aplica {dlls}=native,builtin automaticamente e indica ao {loader} a pasta do perfil. Inicie o jogo pelo AT Launcher para usar seus mods; esta linha só ativa o override:', 'AT Launcher applique automatiquement {dlls}=native,builtin et indique à {loader} le dossier du profil. Lancez le jeu depuis AT Launcher pour utiliser vos mods ; cette ligne active seulement l\'override :', 'AT Launcher setzt {dlls}=native,builtin automatisch und zeigt {loader} den Profilordner. Starte das Spiel über AT Launcher, um deine Mods zu nutzen; diese Zeile aktiviert nur den Override:', 'AT Launcher は {dlls}=native,builtin を自動で設定し、{loader} にプロファイルのフォルダーを渡します。Mod を使うには AT Launcher から起動してください。この行はオーバーライドを有効にするだけです:'],
    'Configurar automáticamente {dlls}=native,builtin en Proton': ['Auto-configure {dlls}=native,builtin in Proton', 'Configurar {dlls}=native,builtin automaticamente no Proton', 'Configurer automatiquement {dlls}=native,builtin dans Proton', '{dlls}=native,builtin in Proton automatisch konfigurieren', 'Proton で {dlls}=native,builtin を自動設定'],
    "Dominio de Nexus Mods (ej. ultrakill, de nexusmods.com/ultrakill)": ["Nexus Mods domain (e.g. ultrakill, from nexusmods.com/ultrakill)", "Domínio do Nexus Mods (ex.: ultrakill, de nexusmods.com/ultrakill)", "Domaine Nexus Mods (ex. : ultrakill, de nexusmods.com/ultrakill)", "Nexus-Mods-Domain (z. B. ultrakill, aus nexusmods.com/ultrakill)", "Nexus Mods のドメイン（例: nexusmods.com/ultrakill の ultrakill）"],
    "Guardar dominio": ["Save domain", "Salvar domínio", "Enregistrer le domaine", "Domain speichern", "ドメインを保存"],
    "Conecta tu cuenta para ver e instalar mods de Nexus Mods en los juegos que tengan un dominio de Nexus.": ["Connect your account to browse and install Nexus Mods mods for games that have a Nexus domain.", "Conecte sua conta para ver e instalar mods do Nexus Mods nos jogos que têm um domínio do Nexus.", "Connectez votre compte pour parcourir et installer des mods Nexus Mods pour les jeux qui ont un domaine Nexus.", "Verbinde dein Konto, um Mods von Nexus Mods für Spiele mit Nexus-Domain anzusehen und zu installieren.", "アカウントを接続すると、Nexus のドメインがあるゲームで Nexus Mods の Mod を閲覧・インストールできます。"],
    "Cuenta": ["Account", "Conta", "Compte", "Konto", "アカウント"],
    "No conectada": ["Not connected", "Não conectada", "Non connecté", "Nicht verbunden", "未接続"],
    "Desconectar": ["Disconnect", "Desconectar", "Déconnecter", "Trennen", "接続解除"],
    "Pega tu clave de API personal de Nexus Mods": ["Paste your personal Nexus Mods API key", "Cole sua chave de API pessoal do Nexus Mods", "Collez votre clé d'API personnelle Nexus Mods", "Füge deinen persönlichen Nexus-Mods-API-Schlüssel ein", "Nexus Mods の個人用 API キーを貼り付け"],
    "Conectar": ["Connect", "Conectar", "Connecter", "Verbinden", "接続"],
    "Tu clave personal es solo para tu propio equipo: AT Launcher la guarda en este equipo y nunca la muestra ni la envía a otro sitio que no sea Nexus Mods.": ["Your personal key is for your own computer only: AT Launcher keeps it on this computer and never shows it or sends it anywhere but Nexus Mods.", "Sua chave pessoal é só para o seu computador: o AT Launcher a guarda neste computador e nunca a mostra nem a envia para outro lugar além do Nexus Mods.", "Votre clé personnelle est réservée à votre ordinateur : AT Launcher la garde sur cet ordinateur et ne l'affiche ni ne l'envoie ailleurs qu'à Nexus Mods.", "Dein persönlicher Schlüssel ist nur für deinen eigenen Rechner: AT Launcher speichert ihn hier und zeigt oder sendet ihn nur an Nexus Mods.", "個人用キーは自分のコンピューター専用です。AT Launcher はこのコンピューターに保存し、表示したり Nexus Mods 以外に送信したりしません。"],
    "Obtener mi clave de API": ["Get my API key", "Obter minha chave de API", "Obtenir ma clé d'API", "Meinen API-Schlüssel holen", "API キーを取得"],
    "Iniciar sesión con Nexus Mods": ["Log in with Nexus Mods", "Entrar com o Nexus Mods", "Se connecter avec Nexus Mods", "Mit Nexus Mods anmelden", "Nexus Mods でログイン"],
    "Estará disponible cuando Nexus Mods registre AT Launcher; mientras tanto usa tu clave de API.": ["Available once Nexus Mods registers AT Launcher; use your API key meanwhile.", "Estará disponível quando o Nexus Mods registrar o AT Launcher; enquanto isso, use sua chave de API.", "Disponible quand Nexus Mods aura enregistré AT Launcher ; en attendant, utilisez votre clé d'API.", "Verfügbar, sobald Nexus Mods AT Launcher registriert; nutze bis dahin deinen API-Schlüssel.", "Nexus Mods が AT Launcher を登録すると利用できます。それまでは API キーを使ってください。"],
    "Iniciar sesión": ["Log in", "Entrar", "Se connecter", "Anmelden", "ログイン"],
    "Abrir enlaces nxm:// con AT Launcher": ["Open nxm:// links with AT Launcher", "Abrir links nxm:// com o AT Launcher", "Ouvrir les liens nxm:// avec AT Launcher", "nxm://-Links mit AT Launcher öffnen", "nxm:// リンクを AT Launcher で開く"],
    "El botón \"Mod Manager Download\" de Nexus abrirá AT Launcher e instalará el mod. Reemplaza al gestor que los abra ahora (Vortex, Mod Organizer...).": ["Nexus's \"Mod Manager Download\" button will open AT Launcher and install the mod. Replaces the manager that opens them now (Vortex, Mod Organizer...).", "O botão \"Mod Manager Download\" do Nexus abrirá o AT Launcher e instalará o mod. Substitui o gerenciador que os abre agora (Vortex, Mod Organizer...).", "Le bouton « Mod Manager Download » de Nexus ouvrira AT Launcher et installera le mod. Remplace le gestionnaire qui les ouvre actuellement (Vortex, Mod Organizer...).", "Die Schaltfläche „Mod Manager Download“ auf Nexus öffnet AT Launcher und installiert die Mod. Ersetzt den Manager, der sie jetzt öffnet (Vortex, Mod Organizer...).", "Nexus の「Mod Manager Download」ボタンで AT Launcher が開き、Mod をインストールします。現在開いているマネージャー（Vortex、Mod Organizer など）の代わりになります。"],
    "Usar AT Launcher": ["Use AT Launcher", "Usar o AT Launcher", "Utiliser AT Launcher", "AT Launcher verwenden", "AT Launcher を使う"],
    "Cuenta gratuita de Nexus: usa \"Abrir en Nexus\" y pulsa \"Mod Manager Download\"; AT Launcher instalará el mod. Para buscar uno concreto, pega su enlace o su número.": ["Free Nexus account: use \"Open on Nexus\" and click \"Mod Manager Download\"; AT Launcher will install the mod. To find a specific one, paste its link or number.", "Conta gratuita do Nexus: use \"Abrir no Nexus\" e clique em \"Mod Manager Download\"; o AT Launcher instalará o mod. Para procurar um específico, cole o link ou o número dele.", "Compte Nexus gratuit : utilisez « Ouvrir sur Nexus » puis « Mod Manager Download » ; AT Launcher installera le mod. Pour en trouver un précis, collez son lien ou son numéro.", "Kostenloses Nexus-Konto: Nutze „Auf Nexus öffnen“ und klicke „Mod Manager Download“; AT Launcher installiert die Mod. Für eine bestimmte Mod füge ihren Link oder ihre Nummer ein.", "Nexus の無料アカウント:「Nexus で開く」から「Mod Manager Download」を押すと AT Launcher が Mod をインストールします。特定の Mod はリンクか番号を貼り付けて探せます。"],
    "Nexus Mods muestra aquí los mods populares y recientes. Para buscar uno concreto, pega su enlace o su número.": ["Nexus Mods shows popular and recent mods here. To find a specific one, paste its link or number.", "O Nexus Mods mostra aqui os mods populares e recentes. Para procurar um específico, cole o link ou o número dele.", "Nexus Mods affiche ici les mods populaires et récents. Pour en trouver un précis, collez son lien ou son numéro.", "Nexus Mods zeigt hier beliebte und neue Mods. Für eine bestimmte Mod füge ihren Link oder ihre Nummer ein.", "ここには Nexus Mods の人気・最新の Mod が表示されます。特定の Mod はリンクか番号を貼り付けて探せます。"],
    "Nexus Mods: cuenta sin conectar": ["Nexus Mods: account not connected", "Nexus Mods: conta não conectada", "Nexus Mods : compte non connecté", "Nexus Mods: Konto nicht verbunden", "Nexus Mods: アカウント未接続"],
    "Conecta tu cuenta de Nexus Mods": ["Connect your Nexus Mods account", "Conecte sua conta do Nexus Mods", "Connectez votre compte Nexus Mods", "Verbinde dein Nexus-Mods-Konto", "Nexus Mods アカウントを接続"],
    "Para ver e instalar mods de {game} desde Nexus Mods, pega tu clave de API en Ajustes → Nexus Mods.": ["To browse and install {game} mods from Nexus Mods, paste your API key in Settings → Nexus Mods.", "Para ver e instalar mods de {game} do Nexus Mods, cole sua chave de API em Configurações → Nexus Mods.", "Pour parcourir et installer des mods de {game} depuis Nexus Mods, collez votre clé d'API dans Paramètres → Nexus Mods.", "Um Mods für {game} von Nexus Mods anzusehen und zu installieren, füge deinen API-Schlüssel unter Einstellungen → Nexus Mods ein.", "{game} の Mod を Nexus Mods から閲覧・インストールするには、設定 → Nexus Mods に API キーを貼り付けてください。"],
    "Ir a Ajustes": ["Go to Settings", "Ir para Configurações", "Aller aux paramètres", "Zu den Einstellungen", "設定へ"],
    "Abrir en Nexus": ["Open on Nexus", "Abrir no Nexus", "Ouvrir sur Nexus", "Auf Nexus öffnen", "Nexus で開く"],
    "Pulsa \"Mod Manager Download\" en Nexus Mods; AT Launcher instalará el mod.": ["Click \"Mod Manager Download\" on Nexus Mods; AT Launcher will install the mod.", "Clique em \"Mod Manager Download\" no Nexus Mods; o AT Launcher instalará o mod.", "Cliquez sur « Mod Manager Download » sur Nexus Mods ; AT Launcher installera le mod.", "Klicke auf Nexus Mods auf „Mod Manager Download“; AT Launcher installiert die Mod.", "Nexus Mods で「Mod Manager Download」を押すと AT Launcher が Mod をインストールします。"],
    "Conectada como {name} ({plan})": ["Connected as {name} ({plan})", "Conectada como {name} ({plan})", "Connecté en tant que {name} ({plan})", "Verbunden als {name} ({plan})", "{name} として接続中（{plan}）"],
    "cuenta gratuita": ["free account", "conta gratuita", "compte gratuit", "kostenloses Konto", "無料アカウント"],
    "Dominio de Nexus Mods: {domain}": ["Nexus Mods domain: {domain}", "Domínio do Nexus Mods: {domain}", "Domaine Nexus Mods : {domain}", "Nexus-Mods-Domain: {domain}", "Nexus Mods ドメイン: {domain}"],
    "Nexus Mods desvinculado de este juego": ["Nexus Mods unlinked from this game", "Nexus Mods desvinculado deste jogo", "Nexus Mods dissocié de ce jeu", "Nexus Mods von diesem Spiel getrennt", "このゲームと Nexus Mods のリンクを解除しました"],
    "Comprobando la clave con Nexus Mods...": ["Checking the key with Nexus Mods...", "Verificando a chave com o Nexus Mods...", "Vérification de la clé auprès de Nexus Mods...", "Schlüssel wird bei Nexus Mods geprüft...", "Nexus Mods でキーを確認中..."],
    "Conectado a Nexus Mods como {name}": ["Connected to Nexus Mods as {name}", "Conectado ao Nexus Mods como {name}", "Connecté à Nexus Mods en tant que {name}", "Mit Nexus Mods verbunden als {name}", "{name} として Nexus Mods に接続しました"],
    "Cuenta de Nexus Mods desconectada": ["Nexus Mods account disconnected", "Conta do Nexus Mods desconectada", "Compte Nexus Mods déconnecté", "Nexus-Mods-Konto getrennt", "Nexus Mods アカウントの接続を解除しました"],
    "Los enlaces nxm:// de Nexus Mods se abrirán con AT Launcher": ["Nexus Mods nxm:// links will open with AT Launcher", "Os links nxm:// do Nexus Mods abrirão com o AT Launcher", "Les liens nxm:// de Nexus Mods s'ouvriront avec AT Launcher", "nxm://-Links von Nexus Mods öffnen sich mit AT Launcher", "Nexus Mods の nxm:// リンクは AT Launcher で開きます"],
    "Instalado {name} v{version} en {game}": ["Installed {name} v{version} in {game}", "{name} v{version} instalado em {game}", "{name} v{version} installé dans {game}", "{name} v{version} in {game} installiert", "{game} に {name} v{version} をインストールしました"],
    "Descargando el mod {mod} de Nexus Mods para {game}...": ["Downloading mod {mod} from Nexus Mods for {game}...", "Baixando o mod {mod} do Nexus Mods para {game}...", "Téléchargement du mod {mod} depuis Nexus Mods pour {game}...", "Mod {mod} wird von Nexus Mods für {game} heruntergeladen...", "{game} 用に Nexus Mods から Mod {mod} をダウンロード中..."],
    "{n} mods actualizados.": ["{n} mods updated.", "{n} mods atualizados.", "{n} mods mis à jour.", "{n} Mods aktualisiert.", "{n} 個の Mod を更新しました。"],
    "Actualiza desde Nexus Mods (\"Abrir en Nexus\"): {mods}.": ["Update from Nexus Mods (\"Open on Nexus\"): {mods}.", "Atualize pelo Nexus Mods (\"Abrir no Nexus\"): {mods}.", "Mettez à jour depuis Nexus Mods (« Ouvrir sur Nexus ») : {mods}.", "Über Nexus Mods aktualisieren („Auf Nexus öffnen“): {mods}.", "Nexus Mods から更新してください（「Nexus で開く」）: {mods}。"],
    "No se pudieron actualizar: {mods}": ["Couldn't update: {mods}", "Não foi possível atualizar: {mods}", "Impossible de mettre à jour : {mods}", "Konnte nicht aktualisiert werden: {mods}", "更新できませんでした: {mods}"],
    "Para {loader}: no se carga": ["For {loader}: won't load", "Para {loader}: não carrega", "Pour {loader} : ne se charge pas", "Für {loader}: wird nicht geladen", "{loader} 用: 読み込まれません"],
    "Se instaló para {loader}, pero este juego usa {current}: no se cargará. Desinstálalo y vuelve a instalarlo.": ["It was installed for {loader}, but this game uses {current}: it won't load. Uninstall it and install it again.", "Foi instalado para {loader}, mas este jogo usa {current}: não vai carregar. Desinstale e instale de novo.", "Il a été installé pour {loader}, mais ce jeu utilise {current} : il ne se chargera pas. Désinstallez-le puis réinstallez-le.", "Es wurde für {loader} installiert, aber dieses Spiel nutzt {current}: Es wird nicht geladen. Deinstalliere es und installiere es erneut.", "{loader} 用にインストールされましたが、このゲームは {current} を使います。読み込まれません。アンインストールしてから入れ直してください。"],
    "{game} también tiene {mods} mods en Nexus Mods (nexusmods.com/{domain}). ¿Vincularlo para verlos aquí?": ["{game} also has {mods} mods on Nexus Mods (nexusmods.com/{domain}). Link it to see them here?", "{game} também tem {mods} mods no Nexus Mods (nexusmods.com/{domain}). Vincular para vê-los aqui?", "{game} a aussi {mods} mods sur Nexus Mods (nexusmods.com/{domain}). Le lier pour les voir ici ?", "{game} hat auch {mods} Mods auf Nexus Mods (nexusmods.com/{domain}). Verknüpfen, um sie hier zu sehen?", "{game} には Nexus Mods にも {mods} 個の Mod があります (nexusmods.com/{domain})。リンクしてここに表示しますか？"],
    "Vincular Nexus Mods": ["Link Nexus Mods", "Vincular Nexus Mods", "Lier Nexus Mods", "Nexus Mods verknüpfen", "Nexus Mods をリンク"],
    "No vincular": ["Don't link", "Não vincular", "Ne pas lier", "Nicht verknüpfen", "リンクしない"],
    'Cargador de mods': ['Mod loader', 'Carregador de mods', 'Chargeur de mods', 'Mod-Loader', 'Modローダー'],
    'Con qué se cargan los mods de este juego. Al cambiarlo, los mods instalados para el anterior siguen en el perfil pero no se cargan.': [
      'What loads this game\'s mods. When you change it, mods installed for the previous loader stay in the profile but are not loaded.',
      'O que carrega os mods deste jogo. Ao trocar, os mods instalados para o anterior continuam no perfil, mas não são carregados.',
      'Ce qui charge les mods de ce jeu. Si vous le changez, les mods installés pour le précédent restent dans le profil mais ne sont pas chargés.',
      'Womit die Mods dieses Spiels geladen werden. Beim Wechsel bleiben die Mods des vorherigen Loaders im Profil, werden aber nicht geladen.',
      'このゲームのModを読み込む仕組みです。変更すると、以前のローダー用のModはプロファイルに残りますが読み込まれません。',
    ],
    'Automático': ['Automatic', 'Automático', 'Automatique', 'Automatisch', '自動'],
    'Cargador de mods: {name}': ['Mod loader: {name}', 'Carregador de mods: {name}', 'Chargeur de mods : {name}', 'Mod-Loader: {name}', 'Modローダー: {name}'],
    'Carpeta de mods del juego: {folder}': ['Game mod folder: {folder}', 'Pasta de mods do jogo: {folder}', 'Dossier de mods du jeu : {folder}', 'Mod-Ordner des Spiels: {folder}', 'ゲームのModフォルダー: {folder}'],
    'Los mods del perfil se copian a {folder} al iniciar con mods y se quitan al iniciar Vanilla.': ['The profile\'s mods are copied to {folder} when you launch modded and removed when you launch vanilla.', 'Os mods do perfil são copiados para {folder} ao iniciar com mods e removidos ao iniciar Vanilla.', 'Les mods du profil sont copiés dans {folder} au lancement avec mods et retirés au lancement Vanilla.', 'Die Mods des Profils werden beim Start mit Mods nach {folder} kopiert und beim Vanilla-Start entfernt.', 'プロファイルのModはMod有効で起動すると {folder} にコピーされ、バニラで起動すると取り除かれます。'],
    'Este cargador no necesita overrides de Proton: inicia el juego desde AT Launcher para que copie tus mods a la carpeta del juego.': ['This loader needs no Proton overrides: launch the game from AT Launcher so it copies your mods into the game folder.', 'Este carregador não precisa de overrides do Proton: inicie o jogo pelo AT Launcher para que ele copie seus mods para a pasta do jogo.', 'Ce chargeur n\'a pas besoin d\'overrides Proton : lancez le jeu depuis AT Launcher pour qu\'il copie vos mods dans le dossier du jeu.', 'Dieser Loader braucht keine Proton-Overrides: Starte das Spiel aus AT Launcher, damit es deine Mods in den Spielordner kopiert.', 'このローダーにProtonのオーバーライドは不要です。AT Launcherからゲームを起動すると、Modがゲームフォルダーにコピーされます。'],
    // Game version on Linux (native build or Proton) and the Steam launch option for native mods
    'Versión del juego en Linux': ['Game version on Linux', 'Versão do jogo no Linux', 'Version du jeu sous Linux', 'Spielversion unter Linux', 'Linuxでのゲームのバージョン'],
    'Automática (la que instaló Steam)': ['Automatic (the one Steam installed)', 'Automática (a que a Steam instalou)', 'Automatique (celle installée par Steam)', 'Automatisch (die von Steam installierte)', '自動 (Steamがインストールしたもの)'],
    'Linux nativa': ['Native Linux', 'Linux nativo', 'Linux natif', 'Natives Linux', 'Linuxネイティブ'],
    'Steam tiene instalada la versión de Windows (se juega con Proton).': ['Steam has the Windows version installed (played with Proton).', 'A Steam instalou a versão para Windows (joga-se com Proton).', 'Steam a installé la version Windows (jouée avec Proton).', 'Steam hat die Windows-Version installiert (läuft mit Proton).', 'SteamにはWindows版がインストールされています (Protonでプレイ)。'],
    'Steam tiene instalada la versión de Linux.': ['Steam has the Linux version installed.', 'A Steam instalou a versão para Linux.', 'Steam a installé la version Linux.', 'Steam hat die Linux-Version installiert.', 'SteamにはLinux版がインストールされています。'],
    'Versión del juego en Linux: {name}': ['Game version on Linux: {name}', 'Versão do jogo no Linux: {name}', 'Version du jeu sous Linux : {name}', 'Spielversion unter Linux: {name}', 'Linuxでのゲームのバージョン: {name}'],
    'Para que Steam cargue los mods en la versión de Linux, añade esto una vez en Steam: Propiedades del juego → General → Opciones de lanzamiento. Iniciado desde Steam sin AT Launcher, el juego sigue sin mods.': [
      'For Steam to load the mods into the Linux version, add this once in Steam: game Properties → General → Launch Options. Started from Steam without AT Launcher, the game still runs without mods.',
      'Para a Steam carregar os mods na versão para Linux, adicione isto uma vez na Steam: Propriedades do jogo → Geral → Opções de inicialização. Iniciado pela Steam sem o AT Launcher, o jogo continua sem mods.',
      'Pour que Steam charge les mods dans la version Linux, ajoutez ceci une fois dans Steam : Propriétés du jeu → Général → Options de lancement. Lancé depuis Steam sans AT Launcher, le jeu reste sans mods.',
      'Damit Steam die Mods in die Linux-Version lädt, füge dies einmal in Steam hinzu: Eigenschaften des Spiels → Allgemein → Startoptionen. Ohne AT Launcher aus Steam gestartet, läuft das Spiel weiter ohne Mods.',
      'SteamがLinux版にModを読み込むよう、Steamで一度だけこれを追加してください: ゲームのプロパティ → 一般 → 起動オプション。AT Launcherを使わずSteamから起動した場合、ゲームはModなしで動きます。',
    ],
    'Opción de lanzamiento copiada': ['Launch option copied', 'Opção de inicialização copiada', 'Option de lancement copiée', 'Startoption kopiert', '起動オプションをコピーしました'],
    'El último inicio con mods no pasó por esta opción, así que el juego se inició sin mods. Revisa que esté en Steam.': [
      'The last modded start did not go through this option, so the game started without mods. Check that it is set in Steam.',
      'O último início com mods não passou por esta opção, então o jogo iniciou sem mods. Verifique se ela está na Steam.',
      "Le dernier lancement avec mods n'est pas passé par cette option, donc le jeu a démarré sans mods. Vérifiez qu'elle est bien dans Steam.",
      'Der letzte Start mit Mods lief nicht über diese Option, daher startete das Spiel ohne Mods. Prüfe, ob sie in Steam eingetragen ist.',
      '前回のMod付き起動はこのオプションを通らなかったため、ゲームはModなしで起動しました。Steamに設定されているか確認してください。',
    ],
    'Funciona: Steam usó la opción el {date}.': ['Working: Steam used the option on {date}.', 'Funciona: a Steam usou a opção em {date}.', "Ça marche : Steam a utilisé l'option le {date}.", 'Funktioniert: Steam hat die Option am {date} verwendet.', '動作中: Steamが{date}にこのオプションを使用しました。'],
    'Steam ya tiene la opción; se comprobará en el próximo inicio con mods.': ['Steam already has the option; it will be checked on the next modded start.', 'A Steam já tem a opção; ela será verificada no próximo início com mods.', "Steam a déjà l'option ; elle sera vérifiée au prochain lancement avec mods.", 'Steam hat die Option bereits; sie wird beim nächsten Start mit Mods geprüft.', 'Steamにはすでにオプションがあります。次回のMod付き起動で確認されます。'],
    'Aún no está en Steam. (Steam guarda sus opciones al cerrarse, así que puede tardar en verse aquí.)': [
      'Not in Steam yet. (Steam saves its options when it closes, so it may take a while to show here.)',
      'Ainda não está na Steam. (A Steam salva suas opções ao fechar, então pode demorar a aparecer aqui.)',
      "Pas encore dans Steam. (Steam enregistre ses options à sa fermeture, cela peut donc prendre du temps à apparaître ici.)",
      'Noch nicht in Steam. (Steam speichert seine Optionen beim Beenden, daher kann es dauern, bis es hier erscheint.)',
      'まだSteamに設定されていません。(Steamは終了時に設定を保存するため、ここに表示されるまで時間がかかることがあります。)',
    ],
    'Carpeta de mods (sin cargador)': ['Mod folder (no loader)', 'Pasta de mods (sem carregador)', 'Dossier de mods (sans chargeur)', 'Mod-Ordner (ohne Loader)', 'Modフォルダー (ローダーなし)'],
    'Carpeta de mods ({path})': ['Mod folder ({path})', 'Pasta de mods ({path})', 'Dossier de mods ({path})', 'Mod-Ordner ({path})', 'Modフォルダー ({path})'],
    'Carpeta dentro del juego donde van los mods (ej. Mods)': ['Folder inside the game where mods go (e.g. Mods)', 'Pasta dentro do jogo onde ficam os mods (ex. Mods)', 'Dossier du jeu où vont les mods (ex. Mods)', 'Ordner im Spiel, in den die Mods kommen (z. B. Mods)', 'ゲーム内のModを置くフォルダー (例: Mods)'],
    'Carpeta de mods dentro del juego': ['Mod folder inside the game', 'Pasta de mods dentro do jogo', 'Dossier de mods dans le jeu', 'Mod-Ordner im Spiel', 'ゲーム内のModフォルダー'],
    'Escribe la carpeta del juego donde van los mods (ej. Mods).': ['Type the game folder where mods go (e.g. Mods).', 'Escreva a pasta do jogo onde ficam os mods (ex. Mods).', 'Indiquez le dossier du jeu où vont les mods (ex. Mods).', 'Gib den Spielordner an, in den die Mods kommen (z. B. Mods).', 'Modを置くゲーム内のフォルダーを入力してください (例: Mods)。'],
    'Pendiente: {name} se instala sola al iniciar con mods': [
      'Pending: {name} installs itself on the first modded launch',
      'Pendente: {name} se instala sozinho ao iniciar com mods',
      'En attente : {name} s\'installe tout seul au lancement avec mods',
      'Ausstehend: {name} installiert sich beim Start mit Mods selbst',
      '保留中: {name} はMod付きで起動すると自動でインストールされます',
    ],
    'Configurado en {path} ({dlls}=native,builtin).': [
      'Set in {path} ({dlls}=native,builtin).',
      'Configurado em {path} ({dlls}=native,builtin).',
      'Configuré dans {path} ({dlls}=native,builtin).',
      'Eingestellt in {path} ({dlls}=native,builtin).',
      '{path} に設定済み ({dlls}=native,builtin)。',
    ],
    '{name} se instalará al iniciar con mods ({error})': [
      '{name} will be installed on the next modded launch ({error})',
      '{name} será instalado ao iniciar com mods ({error})',
      '{name} sera installé au prochain lancement avec mods ({error})',
      '{name} wird beim nächsten Start mit Mods installiert ({error})',
      '{name} は次にMod付きで起動するときにインストールされます ({error})',
    ],
    'Puedes importar mods (.zip / .7z / .rar / .dll) desde "Mods Instalados → + Mod local", o vincular su comunidad de Thunderstore aquí mismo:': [
      'You can import mods (.zip / .7z / .rar / .dll) from "Installed Mods → + Local mod", or link its Thunderstore community right here:',
      'Você pode importar mods (.zip / .7z / .rar / .dll) em "Mods instalados → + Mod local" ou vincular a comunidade do Thunderstore aqui mesmo:',
      'Vous pouvez importer des mods (.zip / .7z / .rar / .dll) depuis « Mods installés → + Mod local », ou lier sa communauté Thunderstore ici :',
      'Du kannst Mods (.zip / .7z / .rar / .dll) über „Installierte Mods → + Lokaler Mod“ importieren oder hier seine Thunderstore-Community verknüpfen:',
      '「インストール済みMod → + ローカルMod」からMod (.zip / .7z / .rar / .dll) を読み込むか、ここでThunderstoreのコミュニティを連携できます:',
    ],
    '{game} usa {loader}. Descarga sus mods (por ejemplo de Nexus Mods) e impórtalos desde "Mods Instalados → + Mod local"; {runtime} se instala sola. También puedes vincular una comunidad de Thunderstore:': [
      '{game} uses {loader}. Download its mods (from Nexus Mods, for example) and import them from "Installed Mods → + Local mod"; {runtime} installs itself. You can also link a Thunderstore community:',
      '{game} usa {loader}. Baixe os mods (por exemplo no Nexus Mods) e importe-os em "Mods instalados → + Mod local"; {runtime} se instala sozinho. Você também pode vincular uma comunidade do Thunderstore:',
      '{game} utilise {loader}. Téléchargez ses mods (sur Nexus Mods, par exemple) et importez-les depuis « Mods installés → + Mod local » ; {runtime} s\'installe tout seul. Vous pouvez aussi lier une communauté Thunderstore :',
      '{game} nutzt {loader}. Lade seine Mods herunter (zum Beispiel von Nexus Mods) und importiere sie über „Installierte Mods → + Lokaler Mod“; {runtime} installiert sich selbst. Du kannst auch eine Thunderstore-Community verknüpfen:',
      '{game} は {loader} を使います。Modをダウンロードして (例: Nexus Mods)「インストール済みMod → + ローカルMod」から読み込んでください。{runtime} は自動でインストールされます。Thunderstoreのコミュニティを連携することもできます:',
    ],
    'Instalado {name}': ['Installed {name}', 'Instalado {name}', '{name} installé', '{name} installiert', '{name} をインストールしました'],
    'Instalado {name} (y {deps})': ['Installed {name} (and {deps})', 'Instalado {name} (e {deps})', '{name} installé (et {deps})', '{name} installiert (und {deps})', '{name} をインストールしました ({deps} も)'],
    'Abrir página del mod': ['Open mod page', 'Abrir página do mod', 'Ouvrir la page du mod', 'Mod-Seite öffnen', 'Modのページを開く'],
    'Consultando Thunderstore...': ['Querying Thunderstore...', 'Consultando Thunderstore...', 'Consultation de Thunderstore...', 'Frage Thunderstore ab...', 'Thunderstoreに問い合わせ中...'],
    'No configurada': ['Not configured', 'Não configurada', 'Non configuré', 'Nicht konfiguriert', '未設定'],
    'Auto-detectado al iniciar': ['Auto-detected on launch', 'Detectado ao iniciar', 'Auto-détecté au lancement', 'Beim Start automatisch erkannt', '起動時に自動検出'],
    'Perfiles — {name}': ['Profiles — {name}', 'Perfis — {name}', 'Profils — {name}', 'Profile — {name}', 'プロファイル — {name}'],
    'Añadido a Favoritos': ['Added to Favorites', 'Adicionado aos Favoritos', 'Ajouté aux Favoris', 'Zu Favoriten hinzugefügt', 'お気に入りに追加しました'],
    'Eliminado de Favoritos': ['Removed from Favorites', 'Removido dos Favoritos', 'Retiré des Favoris', 'Aus Favoriten entfernt', 'お気に入りから削除しました'],
    'Idioma cambiado a {name}': ['Language changed to {name}', 'Idioma alterado para {name}', 'Langue changée en {name}', 'Sprache geändert zu {name}', '言語を {name} に変更しました'],
    'Consola externa de BepInEx activada': ['External BepInEx console enabled', 'Console externo do BepInEx ativado', 'Console externe BepInEx activée', 'Externe BepInEx-Konsole aktiviert', 'BepInEx外部コンソールを有効化しました'],
    'Consola externa de BepInEx ocultada': ['External BepInEx console hidden', 'Console externo do BepInEx ocultado', 'Console externe BepInEx masquée', 'Externe BepInEx-Konsole ausgeblendet', 'BepInEx外部コンソールを非表示にしました'],

    // Workstation Rail, MCP, Scoped Settings & Game/Mod Guides
    'Explorar': ['Explore', 'Explorar', 'Explorer', 'Entdecken', '探索'],
    'Guía de juegos y mods': ['Games & Mods Guide', 'Guia de jogos e mods', 'Guide jeux et mods', 'Spiele- & Mod-Guide', 'ゲーム・Modガイド'],
    'Juego activo': ['Active game', 'Jogo ativo', 'Jeu actif', 'Aktives Spiel', '選択中のゲーム'],
    'Sistema y Configuración': ['System & Configuration', 'Sistema e Configuração', 'Système et Configuration', 'System & Konfiguration', 'システムと設定'],
    'Servidor MCP e IA': ['MCP & AI Server', 'Servidor MCP e IA', 'Serveur MCP et IA', 'MCP- & KI-Server', 'MCP・AIサーバー'],
    'Configuración': ['Configuration', 'Configuração', 'Configuration', 'Konfiguration', '設定'],
    'Cómo usar mods': ['How to mod', 'Como usar mods', 'Comment modder', 'Modding-Anleitung', 'Modの使い方'],
    'Buscar mods online': ['Browse online mods', 'Buscar mods online', 'Chercher des mods en ligne', 'Online-Mods suchen', 'オンラインModを探す'],
    'Explorar mods online': ['Browse online mods', 'Explorar mods online', 'Explorer les mods en ligne', 'Online-Mods durchsuchen', 'オンラインModを探す'],
    'Mods online': ['Online mods', 'Mods online', 'Mods en ligne', 'Online-Mods', 'オンラインMod'],
    'Juegos detectados': ['Detected games', 'Jogos detectados', 'Jeux détectés', 'Erkannte Spiele', '検出されたゲーム'],
    'Estado y actividad': ['Status & activity', 'Estado e atividade', 'État et activité', 'Status & Aktivität', 'ステータスと履歴'],
    'Ficha técnica': ['Technical specs', 'Ficha técnica', 'Fiche technique', 'Technische Daten', '技術仕様'],
    'Cargador activo': ['Active loader', 'Carregador ativo', 'Chargeur actif', 'Aktiver Loader', '使用ローダー'],
    'Estado de instalación': ['Install status', 'Estado da instalação', "État d'installation", 'Installationsstatus', 'インストール状態'],
    'Perfil y mods configurados': ['Profile & configured mods', 'Perfil e mods configurados', 'Profil et mods configurés', 'Profil & konfigurierte Mods', 'プロファイルと設定済みMod'],
    'Guía': ['Guide', 'Guia', 'Guide', 'Anleitung', 'ガイド'],
    'Ver guía completa': ['View full guide', 'Ver guia completo', 'Voir le guide complet', 'Vollständige Anleitung', '完全ガイドを見る'],
    'Importar mod local (.zip / .dll)': ['Import local mod (.zip / .dll)', 'Importar mod local (.zip / .dll)', 'Importer mod local (.zip / .dll)', 'Lokalen Mod importieren (.zip / .dll)', 'ローカルModを追加 (.zip / .dll)'],
    'Importar archivo local': ['Import local file', 'Importar arquivo local', 'Importer un fichier local', 'Lokale Datei importieren', 'ローカルファイルを追加'],
    'Cómo funcionan Thunderstore y Nexus': ['How Thunderstore & Nexus work', 'Como funcionam Thunderstore e Nexus', 'Fonctionnement Thunderstore et Nexus', 'So funktionieren Thunderstore & Nexus', 'ThunderstoreとNexusの使い方'],
    'Editor de Configuración (.cfg)': ['Configuration Editor (.cfg)', 'Editor de Configuração (.cfg)', 'Éditeur de Configuration (.cfg)', 'Konfigurations-Editor (.cfg)', '設定エディター (.cfg)'],
    'Archivos en el perfil': ['Files in profile', 'Arquivos no perfil', 'Fichiers du profil', 'Dateien im Profil', 'プロファイル内のファイル'],
    'Iniciar con Mods para generar archivos .cfg': ['Launch Modded to generate .cfg files', 'Iniciar com Mods para gerar arquivos .cfg', 'Lancer avec Mods pour générer les .cfg', 'Mit Mods starten, um .cfg-Dateien zu erzeugen', 'Mod有効で起動して .cfg を生成'],
    'Solo errores y avisos': ['Errors & warnings only', 'Apenas erros e avisos', 'Erreurs et alertes uniquement', 'Nur Fehler & Warnungen', 'エラーと警告のみ'],
    'Sin salida registrada todavía. Inicia el juego con mods para generar registros.': [
      'No log output yet. Launch the game modded to generate logs.',
      'Nenhuma saída registrada ainda. Inicie o jogo com mods para gerar logs.',
      'Aucune sortie enregistrée. Lancez le jeu avec mods pour générer des journaux.',
      'Noch keine Protokollausgabe. Starte das Spiel mit Mods, um Logs zu erzeugen.',
      'ログ出力がまだありません。Mod有効でゲームを起動すると生成されます。',
    ],
    'No se detectaron líneas de error o advertencia en este registro.': [
      'No error or warning lines found in this log.',
      'Nenhuma linha de erro ou aviso encontrada neste registro.',
      "Aucune ligne d'erreur ou d'avertissement détectée dans ce journal.",
      'Keine Fehler- oder Warnzeilen in diesem Protokoll gefunden.',
      'このログにエラーや警告の行は見つかりませんでした。',
    ],
    'Diagnóstico, Sistema y Proton': ['Diagnostics, System & Proton', 'Diagnóstico, Sistema e Proton', 'Diagnostic, Système et Proton', 'Diagnose, System & Proton', '診断・システム・Proton'],
    'Diagnóstico, Sistema y Doorstop': ['Diagnostics, System & Doorstop', 'Diagnóstico, Sistema e Doorstop', 'Diagnostic, Système et Doorstop', 'Diagnose, System & Doorstop', '診断・システム・Doorstop'],
    'Ejecutar diagnóstico profundo': ['Run deep diagnostic', 'Executar diagnóstico profundo', 'Lancer un diagnostic approfondi', 'Tiefendiagnose ausführen', '詳細診断を実行'],
    'Diagnóstico con IA (MCP)': ['AI Diagnostics (MCP)', 'Diagnóstico com IA (MCP)', 'Diagnostic IA (MCP)', 'KI-Diagnose (MCP)', 'AI診断 (MCP)'],
    'Juego actual': ['Current game', 'Jogo atual', 'Jeu actuel', 'Aktuelles Spiel', '現在のゲーム'],
    'Perfiles y r2modman (.r2z)': ['Profiles & r2modman (.r2z)', 'Perfis e r2modman (.r2z)', 'Profils et r2modman (.r2z)', 'Profile & r2modman (.r2z)', 'プロファイル・r2modman (.r2z)'],
    'Global, Idioma y Nexus Mods': ['Global, Language & Nexus Mods', 'Global, Idioma e Nexus Mods', 'Global, Langue et Nexus Mods', 'Global, Sprache & Nexus Mods', '全体設定・言語・Nexus Mods'],
    'Separada claramente entre ajustes del juego activo, perfiles r2modman y preferencias globales de AT Launcher.': [
      'Clearly organized into current game overrides, r2modman profiles, and global AT Launcher preferences.',
      'Organizada claramente entre ajustes do jogo ativo, perfis r2modman e preferências globais do AT Launcher.',
      'Organisée clairement entre paramètres du jeu actif, profils r2modman et préférences globales AT Launcher.',
      'Klar getrennt nach Einstellungen des aktiven Spiels, r2modman-Profilen und globalen AT Launcher-Optionen.',
      '選択中のゲーム設定、r2modmanプロファイル、AT Launcher全体設定に整理されています。',
    ],
    'Crear o cambiar perfil': ['Create or switch profile', 'Criar ou trocar perfil', 'Créer ou changer de profil', 'Profil erstellen oder wechseln', 'プロファイル作成・切替'],
    'Servidor MCP y Diagnóstico con IA': ['MCP Server & AI Troubleshooting', 'Servidor MCP e Diagnóstico com IA', 'Serveur MCP et Diagnostic IA', 'MCP-Server & KI-Diagnose', 'MCPサーバーとAI診断'],
    'Diagnosticar todos mis juegos': ['Diagnose all my games', 'Diagnosticar todos os meus jogos', 'Diagnostiquer tous mes jeux', 'Alle meine Spiele diagnostizieren', 'すべてのゲームを診断'],
    'Instalar comando MCP': ['Install MCP command', 'Instalar comando MCP', 'Installer la commande MCP', 'MCP-Befehl installieren', 'MCPコマンドをインストール'],
    'Copiar configuración': ['Copy configuration', 'Copiar configuração', 'Copier la configuration', 'Konfiguration kopieren', '設定をコピー'],
    'Configuración MCP copiada al portapapeles': ['MCP configuration copied to clipboard', 'Configuração MCP copiada', 'Configuration MCP copiée', 'MCP-Konfiguration kopiert', 'MCP設定をコピーしました'],
    'Prompt copiado al portapapeles': ['Prompt copied to clipboard', 'Prompt copiado', 'Prompt copié', 'Prompt kopiert', 'プロンプトをコピーしました'],
    'Guía clara de Juegos, Cargadores y Mods': ['Clear Guide to Games, Loaders & Mods', 'Guia claro de Jogos, Carregadores e Mods', 'Guide clair des Jeux, Chargeurs et Mods', 'Klare Anleitung zu Spielen, Loadern & Mods', 'ゲーム・ローダー・Mod完全ガイド'],
    'Añadir un juego': ['Add a game', 'Adicionar um jogo', 'Ajouter un jeu', 'Spiel hinzufügen', 'ゲームを追加'],
    'Ir a Mods online': ['Go to Online Mods', 'Ir para Mods online', 'Aller aux Mods en ligne', 'Zu Online-Mods', 'オンラインModへ'],
    'Ir a Diagnóstico': ['Go to Diagnostics', 'Ir para Diagnóstico', 'Aller au Diagnostic', 'Zur Diagnose', '診断を開く'],
    'Configurar MCP': ['Configure MCP', 'Configurar MCP', 'Configurer MCP', 'MCP einrichten', 'MCPを設定'],
    'Explorar mods': ['Browse mods', 'Explorar mods', 'Parcourir les mods', 'Mods durchsuchen', 'Modを探す'],
    'Importar local': ['Import local', 'Importar local', 'Importer local', 'Lokal importieren', 'ローカル追加'],
    'Diagnóstico': ['Diagnostics', 'Diagnóstico', 'Diagnostic', 'Diagnose', '診断'],
    'SALUDABLE': ['HEALTHY', 'SAUDÁVEL', 'SAIN', 'GESUND', '正常'],
    'CON AVISOS': ['WARNINGS', 'COM AVISOS', 'AVERTISSEMENTS', 'MIT WARNUNGEN', '警告あり'],
    'REQUIERE ATENCIÓN': ['NEEDS ATTENTION', 'REQUER ATENÇÃO', 'ATTENTION REQUISE', 'PRÜFUNG NÖTIG', '要確認'],
    'COMANDO INSTALADO EN ~/.local/bin': ['COMMAND INSTALLED IN ~/.local/bin', 'COMANDO INSTALADO EM ~/.local/bin', 'COMMANDE INSTALLÉE DANS ~/.local/bin', 'BEFEHL IN ~/.local/bin INSTALLIERT', '~/.local/bin に導入済み'],
    'EJECUTABLE LOCAL DISPONIBLE': ['LOCAL BINARY READY', 'EXECUTÁVEL LOCAL DISPONÍVEL', 'EXÉCUTABLE LOCAL DISPONIBLE', 'LOKALE DATEI BEREIT', 'ローカル実行可能'],
  };

  const LANG_INDEX = { en: 0, pt: 1, fr: 2, de: 3, ja: 4 };
  let currentLang = 'en';

  function interpolate(template, vars) {
    if (!vars) return template;
    return String(template).replace(/\{(\w+)\}/g, (match, k) =>
      Object.prototype.hasOwnProperty.call(vars, k) ? String(vars[k]) : match
    );
  }

  function t(esPhrase, vars) {
    const key = String(esPhrase ?? '');
    if (currentLang === 'es' || !Object.prototype.hasOwnProperty.call(LANG_INDEX, currentLang)) {
      return interpolate(key, vars);
    }
    const row = TABLE[key];
    if (!row) return interpolate(key, vars);
    const translated = row[LANG_INDEX[currentLang]] || key;
    return interpolate(translated, vars);
  }

  function translateSubtree(root) {
    if (!root) return;

    // 1. Walk text nodes without touching icons, code blocks, or dynamic values
    const walker = document.createTreeWalker(root, NodeFilter.SHOW_TEXT, {
      acceptNode(node) {
        const parent = node.parentElement;
        if (!parent) return NodeFilter.FILTER_REJECT;
        const tag = parent.tagName;
        if (tag === 'SCRIPT' || tag === 'STYLE' || tag === 'PRE' || tag === 'TEXTAREA' || tag === 'CODE') {
          return NodeFilter.FILTER_REJECT;
        }
        if (parent.closest && parent.closest('[data-no-i18n]')) {
          return NodeFilter.FILTER_REJECT;
        }
        if (parent.classList && parent.classList.contains('material-symbols-outlined')) {
          return NodeFilter.FILTER_REJECT;
        }
        return NodeFilter.FILTER_ACCEPT;
      },
    });

    let node = walker.nextNode();
    while (node) {
      if (node._origEs === undefined) {
        const raw = node.nodeValue || '';
        const trimmed = raw.trim();
        if (trimmed && Object.prototype.hasOwnProperty.call(TABLE, trimmed)) {
          const lead = raw.match(/^\s*/)[0];
          const trail = raw.match(/\s*$/)[0];
          node._origEs = trimmed;
          node._leadWs = lead;
          node._trailWs = trail;
        } else {
          node._origEs = null;
        }
      }
      if (node._origEs) {
        node.nodeValue = `${node._leadWs}${t(node._origEs)}${node._trailWs}`;
      }
      node = walker.nextNode();
    }

    // 2. Translate placeholders, titles, and aria-labels
    const attrs = [
      ['placeholder', '_origPh'],
      ['title', '_origTitle'],
      ['aria-label', '_origAria'],
    ];
    if (root.querySelectorAll) {
      root.querySelectorAll('[placeholder],[title],[aria-label]').forEach((el) => {
        attrs.forEach(([attrName, propName]) => {
          if (!el.hasAttribute(attrName)) return;
          if (el[propName] === undefined) {
            const val = (el.getAttribute(attrName) || '').trim();
            el[propName] = Object.prototype.hasOwnProperty.call(TABLE, val) ? val : null;
          }
          if (el[propName]) {
            el.setAttribute(attrName, t(el[propName]));
          }
        });
      });
    }
  }

  function applyLanguage(langCode) {
    const clean = LANGUAGES[langCode] ? langCode : 'en';
    currentLang = clean;
    document.documentElement.lang = clean;

    const meta = LANGUAGES[clean];
    const infoLabel = document.getElementById('info-lang-label');
    if (infoLabel) infoLabel.textContent = meta.label;

    const settingsSelect = document.getElementById('settings-lang-select');
    if (settingsSelect && settingsSelect.value !== clean) {
      settingsSelect.value = clean;
    }

    document.querySelectorAll('.info-lang-option').forEach((item) => {
      const sel = item.getAttribute('data-lang') === clean;
      item.classList.toggle('bg-dark-primary/15', sel);
      item.classList.toggle('text-dark-primary', sel);
      item.classList.toggle('text-dark-on-surface', !sel);
      const chk = item.querySelector('.info-lang-check');
      if (chk) chk.classList.toggle('opacity-0', !sel);
    });

    if (document.body) {
      translateSubtree(document.body);
    }
  }

  function getLocale() {
    return (LANGUAGES[currentLang] && LANGUAGES[currentLang].locale) || 'en-US';
  }

  function getLanguage() {
    return currentLang;
  }

  function getLanguageLabel(code) {
    return (LANGUAGES[code] && LANGUAGES[code].label) || 'English';
  }

  if (document.readyState === 'loading') {
    document.addEventListener('DOMContentLoaded', () => applyLanguage(currentLang), { once: true });
  } else {
    applyLanguage(currentLang);
  }

  window.AT_I18N = {
    LANGUAGES,
    t,
    applyLanguage,
    translateSubtree,
    getLocale,
    getLanguage,
    getLanguageLabel,
  };
})();
