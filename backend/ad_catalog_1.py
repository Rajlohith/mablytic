"""Demonstration ad catalog, part 1. All advertisers are fictional. Row: advertiser|headline|copy|CTA label."""

TECH = """
Quillstack|Commit messages that write themselves|A terminal helper that drafts clear commit messages from your staged diff. Works offline.|Try the commit helper
Brightlane Cloud|Deploy a side project in four minutes|Push your repo, get a URL and automatic HTTPS. Free tier with no card needed.|Deploy your first app
Tessera Labs|A password manager your whole team will use|Shared vaults, hardware key support and an audit log that fits on one screen.|Start a team vault
Nordwell Devices|A 14-inch laptop that lasts the workday|Twelve-hour battery, a matte display and a keyboard with real key travel. 30-day returns.|Compare the 14-inch models
Kiln Editor|The code editor that starts before you blink|Opens large repos in under a second, with multi-cursor editing and built-in terminals.|Download Kiln free
Parsnip Analytics|Dashboards for people who dislike dashboards|Connect a spreadsheet, ask a question in plain words and get one clear chart.|Build your first chart
Halyard Security|Spot leaked secrets before they ship|Scans every commit for API keys and tokens and blocks the push with a one-line fix.|Scan a repository
Ostrava Audio|Noise-cancelling earbuds under $90|Six hours per charge, a pocket-sized case and a fit guide for three ear sizes.|Find your earbud fit
Loomwork|Meeting notes that turn into task lists|Nothing is recorded: paste your notes and get owners and deadlines back.|Turn notes into tasks
Copperline|A 4K webcam with a physical privacy shutter|Auto-framing, true-color sensor and a slide cover you can see from across the room.|See the 4K webcam
Fathom Stack|Database backups you can actually restore|Nightly snapshots with one-click test restores, so a backup is proven before you need it.|Test a restore today
Marlow Mobile|A phone case that survives the drop test|Tested from two metres onto concrete, with a raised lip for the screen and camera.|Shop rugged cases
Teal Terminal|Split your terminal without learning a new shortcut set|Tabs, panes and saved layouts, with the keybindings you already know.|Get Teal Terminal
Ironbark Systems|A home server for people who want their data home|Quiet, low-power and ready for photo backups, media and a private calendar.|Explore home servers
Cascade API|Mock any API in two minutes|Describe the response, get a live endpoint and share it with your front-end team.|Create a mock endpoint
Pebble Charge|A 65-watt charger the size of a matchbox|Folds flat for a bag, charges a laptop and a phone together, and runs cool.|See the 65-watt charger
Sedge Notes|Notes that link themselves|Type a name or a topic and the app suggests the notes you probably meant to connect.|Start linking notes
Veridian Monitors|A 32-inch curved display for long spreadsheets|Anti-glare coating, a built-in USB hub and a stand that tilts, swivels and rotates.|View the curved display
Argent Mail|Email with a calm inbox mode|Batches newsletters into one daily digest and keeps the rest of your inbox for people.|Switch to calm mail
Bellwether CI|Builds that finish before your coffee cools|Cached dependencies and parallel jobs cut a typical pipeline from twelve minutes to four.|Speed up my pipeline
Tarn Wearables|A fitness-free smart band for notifications only|Battery for ten days, a clear display and no accounts to create.|Look at the simple band
Quarry Docs|API documentation your users will not skim past|Interactive examples, copy-ready snippets and search that finds the right endpoint.|Preview a docs site
Solace Home|A smart thermostat with a manual dial|Learns your schedule, but you can always turn the ring yourself.|Check thermostat fit
Driftwood VPN|A VPN that explains what it does|Plain-language privacy policy, independent audits published every year and no logging.|Read the audit report
Obelisk Keyboards|A 75% keyboard with swappable switches|Hot-swap sockets, gasket mounting and a case in recycled aluminium.|Build your keyboard
Linden Scan|Turn paper receipts into clean expense rows|Snap a photo, confirm the total and export a tidy file for your accountant.|Scan your first receipt
Harbor Flow|Automate the boring half of your week|Connect your calendar, forms and spreadsheets with simple if-this-then-that recipes.|Automate a task
Vantor Drives|A 2 TB portable SSD that fits a keyring|Reads at 1,000 MB/s, with a rubber sleeve and a five-year warranty.|Pick a portable drive
Mosaic Design Kit|A component library with no opinions about your app|Accessible buttons, menus and dialogs you can style from scratch.|Browse the components
Ember Lens|Code review that catches what linters miss|Highlights risky changes, missing tests and unclear names before a human opens the pull request.|Review a pull request
Cobalt Print|A laser printer that skips the cartridge subscription|Mono, double-sided and compatible with third-party toner. Setup takes five minutes.|See the printer line
Windrose Sync|Keep two laptops exactly the same|Settings, extensions and shell config follow you from one machine to the next.|Sync my machines
""".strip().splitlines()

GAMING = """
Moonfield Games|A cosy farming game with no fail state|Plant, decorate and chat with the village. No timers, no pressure, no microtransactions.|Wishlist Moonfield
Gridlock Gear|A controller with remappable back paddles|Hall-effect sticks that never drift, plus a two-year warranty.|See the controller
Tallow Interactive|A tactical card battler with a daily puzzle|Fifteen minutes a day, a new board each morning and a calm leaderboard.|Play today's puzzle
Brazen Peak Studio|Co-op climbing for you and three friends|Rope up, share gear and decide who goes first on the ice wall.|Watch the climb trailer
Pixelmoss|A retro handheld that plays the classics|Five-inch screen, eight-hour battery and a library of licensed arcade titles.|Compare the handhelds
Stoneboat Audio|Headset with a mic that drops background noise|Detachable boom, memory-foam pads and a wired and wireless mode.|Try the headset
Orrery Works|Build a tiny solar system, then watch it fall apart|A physics sandbox where every orbit is yours to fix. Mod support included.|Start the sandbox
Fenwick Chairs|A gaming chair for people who sit eight hours|Adjustable lumbar support, breathable mesh and a seat that does not flatten.|Check the chair sizes
Parallax Racing|Rally stages that change with the weather|Rain, fog and snow reshape the grip and the line you take. Split-screen included.|Race a free stage
Delta Vine|A roguelike where your pet does the fighting|Train a companion between runs and unlock new abilities for every biome.|Meet your companion
Mantle Peripherals|A mouse pad big enough for the whole desk|Stitched edges, a non-slip base and a surface tuned for both low and high sensitivity.|Choose a desk mat
Cinder Quest|A text adventure with real consequences|Every choice is remembered. Replay the same chapter and find a different ending.|Begin chapter one
Helix Arcade|Weekly tournaments for casual puzzle players|Join free brackets, climb a ladder and win seasonal cosmetics.|Join this week's bracket
Tidewater Studio|A fishing game with a quiet soundtrack|Cast, wait and collect. Perfect for ten minutes before bed.|Try the demo
Rivet and Rook|A chess variant for people who like surprises|Two extra pieces, one new rule and fresh strategy for experienced players.|Learn the variant
Lumen Rigs|A prebuilt PC tuned for 1440p play|Quiet cooling, a clear parts list and free upgrade advice for two years.|Configure a PC
Quillfeather|A narrative game about running a lighthouse|Write the log, repair the lamp and decide who to trust when a storm arrives.|Read the first logbook
Tern Controls|A fight stick with a clear quality guarantee|Arcade-grade buttons, a bundled tool kit and swappable gates.|See the fight stick
Sparrowhawk Co-op|A party game for six people on one screen|Short rounds, large buttons and a mode for players who have never held a controller.|Plan game night
Blue Heron Games|A city builder with an honest tutorial|Learn zoning, traffic and budgets one step at a time, with undo for every mistake.|Build your first town
Vault Seven|An escape-room series you can play with friends|Episode puzzles, shared clue boards and a hint system that never gives it away.|Start episode one
Nimbus Streams|A game-streaming plan with no hardware needed|Play on a laptop, tablet or phone with a steady connection. Cancel monthly.|Check my connection
Gantry Labs|A robot-programming game for curious beginners|Drag blocks to move a robot, then switch to real code when you are ready.|Program your first robot
Maple Dice|Board-game nights delivered monthly|A new tested game, a rules summary and a playlist for each box.|Choose a game box
Kestrel VR|A virtual-reality headset that fits over glasses|Comfortable strap, wide field of view and a setup assistant that takes two minutes.|See the VR headset
Ashfall Studio|A tower-defence game built around the seasons|Winter freezes your paths, spring floods them, and every wave changes the map.|Play the free season
Pocket Tundra|A turn-based game you can play in a queue|One-handed controls, no ads between turns and a save that follows you everywhere.|Download Pocket Tundra
Ludwig and Lark|A mystery game with hand-drawn suspects|Interview each character, compare their stories and make one accusation.|Open the case file
Redwood Capture|A capture card that just works|Plug in, record at 1080p and stream with no driver hunting.|Look at capture cards
Zephyr Tiles|A word game for slow Sundays|One shared puzzle per day, no timers and a friendly archive of past games.|Play today's tiles
Basalt Motion|A flight sim with a gentle learning curve|Guided lessons, live weather and cockpits you can understand before takeoff.|Take a first flight
Cardamom Games|A cooking-chaos game for two|Chop, plate and shout. Local co-op that stays fun after the tenth try.|See the kitchen trailer
""".strip().splitlines()

FITNESS = """
Fernbrook Outfitters|A rain shell that packs into its own pocket|Taped seams, a roomy hood and a weight you forget you are carrying.|Shop the rain shell
Ironoak Gym|A gym that does not require a contract|Month to month, 24-hour access and a quiet floor for lifting.|Take a day pass
Halcyon Band|Resistance bands with a coaching guide inside|Five levels, a door anchor and a printed four-week plan for beginners.|Get the band set
Stridewell|Running shoes fitted by video, not guesswork|Send a short clip of your stride and get a recommendation from a coach.|Get a stride check
Plankwork|Ten-minute mobility routines for desk workers|Short video sessions for neck, hips and shoulders. No equipment needed.|Try a mobility session
Riverstone Cycles|A commuter bike with built-in lights|Chain guard, mudguards and a frame that fits riders from five foot two.|Find a commuter bike
Cadence Coach|A training plan that adapts when life gets busy|Missed a run? The plan shifts the week instead of making you catch up.|Build my plan
Tamarack Yoga|A beginner yoga series with no headstands|Twenty classes, calm pacing and a guide to every pose.|Start the beginner series
Quill and Barbell|A home barbell set that fits under the bed|Adjustable plates, a bar that stores in two pieces and a starter programme.|See the home set
Gale Swim|Goggles that do not leak or fog|Wide seals, anti-fog coating and three nose-bridge sizes in the box.|Pick your goggles
Sunrise Steps|Walking challenges with friends|Pick a goal, invite a group and see a simple weekly chart.|Start a challenge
Trailhead Pack|A 12-litre hydration vest for long runs|Two soft flasks, a rear pocket and a fit that does not bounce.|Check the vest sizes
Anvil Kettlebells|Kettlebells with a flat base and a smooth handle|Single-piece cast, clearly marked weights and a free swing tutorial.|Shop kettlebells
Kelp Recovery|A foam roller with a beginner map|Textured surface, a travel size and an illustrated guide for sore legs.|Roll out tight legs
Meridian Fit|A fitness tracker with a week-long battery|Heart rate, sleep and steps. No subscription needed to see your data.|Compare trackers
Birchwood Climbing|Indoor climbing classes for first-timers|Learn knots, falling and footwork in a single two-hour session.|Book a first class
Paloma Pilates|Reformer classes in small groups of six|Individual adjustments, clear cues and a studio that is easy to find.|Reserve a trial class
Northbound Skis|A ski rental service that waits at the lift|Pick a size online, collect on arrival and swap if the fit is wrong.|Reserve your skis
Cobble Running Club|Weekly group runs for every pace|Pace groups from walk-run to tempo, with a coffee stop afterwards.|Find a group run
Tidal Rowers|A compact rowing machine for small flats|Folds upright in seconds, runs quietly and tracks a clear split time.|See the rower
Fieldnote Fitness|A workout log that stays out of your way|Add a set in two taps, see progress over time and export everything.|Start logging
Lark Stretch|Ten-minute stretch breaks for long meetings|A timer, a short routine and a nudge that is polite.|Add stretch breaks
Weald Outdoors|Guided hiking weekends with small groups|Local guides, packed lunches and a pace set by the slowest walker.|See hiking weekends
Peak Pantry|Trail snacks without the sugar rush|Nuts, seeds and dried fruit in pouches that survive a rucksack.|Try the sample box
Ember Boxing|Boxing basics for beginners, no sparring|Learn footwork, combinations and fitness in a friendly small class.|Book a boxing intro
Crestline Court|Pickleball lessons for new players|Equipment included, a coach on every court and a mixed-age evening session.|Join a lesson
Orchard Lane Fitness|A parent-and-child movement class|Playful circuits for ages four to seven with a parent taking part.|Find a family class
Shoal Dive Shop|Beginner scuba courses in calm water|Small groups, patient instructors and a certification that lasts for life.|Plan a first dive
Tempo Treadmills|A quiet treadmill for apartment living|Shock-absorbing deck, whisper-quiet motor and a fold-flat design.|See the quiet treadmill
Savanna Strength|Strength training for runners|Twice-weekly sessions that build power without adding bulk.|Add strength to running
Waymark Hikes|A trail app that works without signal|Download a map, follow the line and see your elevation at a glance.|Download a trail map
Jasper Jump|Skipping ropes with a weighted handle|Smooth bearings, adjustable length and a beginner routine card.|Choose a rope
Maren Mat Co|A yoga mat that stays put on wood floors|Natural rubber, a six-millimetre cushion and an alignment guide.|Shop non-slip mats
""".strip().splitlines()
