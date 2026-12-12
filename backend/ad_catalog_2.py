"""Demonstration ad catalog, part 2. All advertisers are fictional. Row: advertiser|headline|copy|CTA label."""

HEALTH = """
Duskfield Bedding|A pillow that adjusts to how you sleep|Add or remove the fill until your neck feels level. Washable cover and a 60-night trial.|Adjust my pillow
Stillbrook Breath|Breathing exercises for the middle of a busy day|Ninety-second guided resets you can do at a desk. No headphones required.|Try a ninety-second reset
Willowmere Clinic|Same-week appointments with a family doctor|Book online, see a clinician within five days and get notes in your inbox.|Book a family appointment
Sage Hearing|A hearing check you can do from the sofa|A short online test, a clear result and a list of local clinics if you need more.|Take the hearing test
Alder Pharmacy|Prescription refills with a reminder before you run out|Text reminders, home delivery and a pharmacist you can message.|Set up refills
Clover Dental|Check-ups in the evening, no waiting-room wait|Late appointments, a gentle hygienist and clear prices before treatment.|Find an evening slot
Brightwater Eye Care|An eye test and frames in one visit|Thirty-minute exam, honest advice and frames from sixty dollars.|Book an eye test
Teasel Wellness|Herbal teas for evenings that wind down slowly|Caffeine-free blends with ingredients listed in full. Small tins, no sampler waste.|Sample the evening tea
Hearth Physio|Physiotherapy for desk-bound backs|Assessment, a short exercise plan and a follow-up call after two weeks.|Book a physio assessment
Moss and Mortar|Mental-health journalling, with prompts|Short daily questions, a private journal and a monthly summary only you can see.|Begin journalling
Thistle Sleep|A sleep tracker that does not need a watch|A thin sensor under the mattress tracks rest and shows a plain weekly chart.|See the sleep sensor
Everly Nutrition|A registered dietitian by video, from $39|Practical advice for real schedules. No meal-replacement shakes.|Meet a dietitian
Plume Skin|Fragrance-free moisturiser for sensitive skin|Five ingredients, dermatologist-tested and a refill pouch to cut waste.|Shop the moisturiser
Orchid Air|A HEPA air purifier for small bedrooms|Whisper-quiet night mode, a filter-life light and a replacement plan.|Check purifier sizes
Harrow Health|An annual health summary in one page|Upload your results and get a plain-language overview to take to your appointment.|Get my summary page
Mistral Respiratory|A pocket peak-flow tracker|Log readings, spot patterns and print a clear chart for your clinic visit.|Start tracking readings
Dune Vitamins|A multivitamin with the label on the front|Every dose and ingredient is listed upfront, with no proprietary blends.|Read the full label
Sparrow Therapy|Online therapy with a licensed counsellor|Match within two days, message between sessions and switch counsellors any time.|Get matched this week
Aster Ergonomics|A sit-stand desk converter for rented flats|Lifts a laptop and a monitor, folds flat and needs no drilling.|Compare desk converters
Juniper First Aid|A first-aid kit organised by situation|Colour-coded pouches for cuts, burns and allergies, plus a pocket guide.|Build my first-aid kit
Larch Orthotics|Insoles fitted from a foot scan|Scan with your phone, choose a firmness and return within 60 days if they do not suit.|Scan my feet
Coral Cove Spa|A gentle massage service that comes to you|Licensed therapists, quiet equipment and fixed prices by the hour.|Book a home massage
Fennel and Fern|A guide to caring for ageing parents|A free checklist covering appointments, home safety and paperwork.|Download the checklist
Cypress Allergy|Pollen forecasts for your postcode|Daily counts, a seven-day outlook and a reminder to take your own medication.|See my pollen forecast
Borealis Light|A sunrise alarm that eases you awake|Warm light builds over thirty minutes, with a quiet chime as a backup.|See the sunrise alarm
Amberly Care|Home blood-pressure monitors, validated|Clinically validated cuffs, large-print displays and a free log sheet.|Choose a monitor
Wren Postnatal|A postnatal class with a physiotherapist|Gentle exercises, a pelvic-floor guide and time to meet other parents.|Join a postnatal class
Ibis Hydration|A water bottle that reminds you gently|Lights up once an hour. No app, no account, no data collected.|Shop the bottle
Pomelo Eye Drops|Preservative-free drops for dry eyes|Single-use vials, travel-friendly and recommended by optometrists.|Find out if they suit
Hollin Health Plans|Compare dental plans without a phone call|Plain tables, no hidden waiting periods and one page of terms.|Compare dental plans
Rowan Daylight|A light therapy lamp for dark winter mornings|Ten thousand lux, adjustable stand and a timer that switches itself off.|See the daylight lamp
Penstemon Pharmacy|Travel vaccines and advice in one appointment|A short consultation, a printed schedule and reminders for follow-up doses.|Plan travel vaccines
Marram Posture|A posture reminder that vibrates once|Clip it on, set a baseline and get a weekly summary of good days.|Try the reminder
""".strip().splitlines()

FOOD = """
Harrow Roasters|Decaf that tastes like coffee|Swiss-water process beans, roasted fresh and shipped in a one-way valve bag.|Try the decaf
Basil and Birch|A weekly vegetable box with a recipe for every leaf|Local growers, honest sizing and a swap list for things you dislike.|Build a vegetable box
Saltmarsh Kitchen|Weeknight dinners in twenty minutes|Three ingredients you probably own, plus a card that shows each step.|Browse quick dinners
Pepperwick Spices|Whole spices ground to order|Pick a blend, choose a grind and get it in a resealable tin.|Build a spice blend
Orchard and Oak|Seasonal fruit boxes from a family orchard|Apples, pears and plums picked on Monday and at your door by Wednesday.|Order a fruit box
Dovetail Bakery|Sourdough delivered while it is still warm|A twenty-four hour ferment, a crisp crust and no additives.|Reserve a loaf
Tallgrass Dairy|Milk in glass bottles with a returnable deposit|Local pasture, collected by your milkperson and cleaned for reuse.|Start glass-bottle milk
Maple and Moss|A plant-based cookbook for beginners|Forty simple dishes, a shopping list for each and photographs of every one.|Peek inside the cookbook
Cobalt Ice Cream|Small-batch ice cream in flavours you will not find elsewhere|Brown butter, black sesame and roasted strawberry. Pints ship in dry ice.|Choose a flavour
Fogbank Tea House|Single-estate tea, brewed correctly|Includes a timer card and the best water temperature for each leaf.|Sample single-estate tea
Kindle Grill|A charcoal grill that lights in five minutes|Chimney-free design, easy ash removal and a lid that actually seals.|See the grill
Lantern Noodles|Hand-pulled noodles, ready in three minutes|Fresh noodles with a separate broth packet. No artificial flavours.|Try the noodle box
Quince and Quill|A weekly recipe email for curious cooks|One recipe, one technique and one swap for each. Free and unsubscribe anytime.|Get the Friday recipe
Bramble Preserves|Small-batch jam with no pectin shortcuts|Whole fruit, plenty of time on the stove and a recipe card on every jar.|Taste the jam
Anchor Fishmonger|Sustainable seafood, filleted and ready to cook|Line-caught, traceable by boat and delivered on ice in recycled insulation.|See this week's catch
Tamsin Wine Club|Three bottles a month, chosen by a sommelier|Smaller producers, clear tasting notes and the option to skip any month.|Join the wine club
Corvid Coffee Gear|A hand grinder that stays consistent|Steel burrs, a comfortable crank and spare parts for ten years.|Compare hand grinders
Fennel Street Market|Neighbourhood grocery delivery in 90 minutes|Fresh produce, pantry staples and a driver who sends a photo of substitutions.|Check my postcode
Hazel and Hive|Honey from named hives in your region|Raw, unblended and labelled with the apiary and harvest date.|Taste local honey
Pine Ridge Butchers|A meat box with cooking guides|Whole-animal cuts, simple marinades and recipes for every cut.|Order a butcher box
Saffron Table|Lunch boxes for office teams|Weekly menus, dietary labels and a single invoice for the whole group.|Plan a team lunch
Wick and Whisk|A baking club with a kit every month|Pre-measured dry ingredients, a clear method and a video for each step.|Join the baking club
Rustic Crumb|Gluten-free bread that does not crumble|Soft crumb, real crust and no gums. Freezes well and slices thin.|Order gluten-free bread
Juniper Spirits|A zero-alcohol aperitif for early evenings|Bitter orange, herbs and a dry finish. Pour over ice with soda.|Try the aperitif
Tidepool Pantry|Seaweed snacks that taste of the sea, in a good way|Crisp sheets, light seasoning and no palm oil.|Try the sea snacks
Barley and Birch|Craft sodas with half the sugar|Real fruit, a pinch of salt and no sweetener aftertaste.|Mix a sampler case
Marigold Chocolates|Chocolate bars with the origin on the wrapper|Named farms, fair prices and a flavour wheel inside the box.|Taste single-origin chocolate
Thyme Capsule|A herb garden for a north-facing window|Self-watering pots, seed packs and a growing guide for dim kitchens.|Start a window garden
Peregrine Pizza|A pizza oven for the back garden|Reaches 450 degrees in ten minutes and cooks a pizza in ninety seconds.|See the pizza oven
Dill and Dandelion|Foraged-ingredient cooking class for beginners|Learn five safe wild ingredients and cook them together.|Book a foraging class
Oyster Cart|Street-food festival tickets, family friendly|Over forty stalls, a kids' corner and a recycling scheme for every plate.|Get festival tickets
Cardinal Kitchenware|A chef's knife that holds an edge|Forged blade, balanced handle and a free sharpening reminder.|Hold the chef's knife
Granary Lane|A grain subscription for adventurous bakers|Spelt, rye and emmer, milled in small batches with baking notes.|Try a grain box
""".strip().splitlines()

TRAVEL = """
Skyvale Air|Short-haul flights with a seat that reclines|Standard legroom, free water and a fare that includes a cabin bag.|See Skyvale seats
Wanderline|A city guide written by people who live there|Offline maps, neighbourhood walks and a short list of places worth the queue.|Open a city guide
Slowline Rail|Night trains across the mountains|Private cabins, a dining car and wake-up coffee as you arrive.|Look at night trains
Cairn Hostels|Hostels that do quiet nights|Private rooms, silent floors after ten and a kitchen for guests.|Find a quiet hostel
Borough Walks|Walking tours with a local historian|Small groups, no microphones and a coffee stop halfway through.|Book a walking tour
Tern Island Ferries|Island hopping with a single pass|Seven islands, flexible dates and a timetable that works on your phone.|Plan island hopping
Larkspur Lodges|Family cabins by a quiet lake|Wood stoves, rowing boats and no television. Two-night minimum.|Check cabin dates
Compass Row|Travel insurance that explains the exclusions first|Plain language, instant certificates and a real person on the emergency line.|Get a quote
Vesper Hotels|A hotel that lets you check in at any hour|Book twenty-four hours from arrival, not from a fixed afternoon time.|Find a hotel stay
Pilgrim Roads|Guided walks on historic pilgrim routes|Luggage transfers, small groups and evening talks at each stop.|See pilgrim walks
Kestrel Camper|Campervans for first-time road-trippers|Two-berth models, a walkthrough on pickup and 24-hour support.|Hire a campervan
Mistral Cruises|Small-ship cruises with no casino|A hundred guests, local guides and stops in ports big ships skip.|Browse small-ship cruises
Harbourlight Stays|Apartments by the sea with a weekly rate|Kitchens, laundry and a host who answers the same day.|See seaside stays
Fjordway|A coastal road trip planner|Pick your start and end, and get a route with viewpoints and fuel stops.|Plan a coastal route
Redfern Rentals|Car hire with the full price up front|No surprise fees at the desk. Free cancellation up to 48 hours.|Compare car hire
Silk Route Tours|Small-group trips along old trade routes|Twelve travellers, a local guide and time to wander at each stop.|View route dates
Dunmore Bikes|Cycle holidays with luggage transfer|Gentle gradients, a route booklet and a bike fitted at the start.|Plan a cycling week
Orchid Tropics|Beach stays with a reef-safe policy|Eco-certified rooms, shaded walkways and a marine biologist on site.|Check beach dates
Atlas Passport|A passport photo service by post|Upload a picture and get a compliant print by return mail.|Send my photo
Rowan Retreats|Silent retreats in the Highlands|Three-day stays, simple meals and guided walks between sessions.|See retreat dates
Mariner Ports|Ferry crossings with pet-friendly cabins|Space for dogs, a lounge area and a deck for walks.|Book a pet cabin
Terrace Trails|Vineyard stays with a cycling trail|Tastings by appointment, bikes at reception and a table for dinner.|Find a vineyard stay
Summit Guides|Winter mountain skills for beginners|Learn navigation, avalanche awareness and kit selection with a qualified guide.|Join a skills course
Bluebell Gardens Tours|Garden tours in spring and autumn|Coach travel, a guide who knows the plants and lunch included.|Browse garden tours
Gannet Wildlife|Puffin-spotting boat trips|Small boats, expert guides and seasonal sailings from April to July.|Book puffin season
Moor and Mist|Self-guided walking holidays in the national park|Maps, a booked route and lodgings arranged at every stop.|Choose a walking route
Tangerine Hotels|Late checkout, always included|Stay until two in the afternoon at no extra charge.|See flexible hotels
Hollow Hill Glamping|Glamping near a dark-sky reserve|Heated tents, a telescope on loan and a fire pit for every pitch.|Check glamping dates
Kite Flight Alerts|Price alerts for the flights you actually want|Set your route and dates, and get one email when the fare drops.|Create a fare alert
Carraway Coaches|Direct coaches between small cities|Free seat reservations, power sockets and a luggage allowance that fits a family.|Find a coach route
Olive Branch Villas|Villas in the south with a house cook|Seven nights, a private pool and groceries ready on arrival.|Browse villas
Tidewalk Tours|Low-tide walks to tidal islands|Safe crossing times, local stories and waterproof boots to borrow.|Plan a tidal walk
""".strip().splitlines()
