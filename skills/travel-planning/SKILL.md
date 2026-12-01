---
name: travel-planning
description: Plan trips - destinations, day-by-day itineraries, flights, trains and hotels compared on price and timing, visas and entry rules, weather, budget, packing lists and local tips - and keep everything in one plan file. Never books or pays without the user's explicit confirmation. Use when the user says "plan a trip to", "find flights to", "hotels in", "itinerary for", "do I need a visa", "what should I pack", or "weekend getaway".
license: Apache-2.0
allowed-tools: web.search web.open files.write timer.set screen.capture
metadata:
  author: kairo
  version: "1.0"
  kairo-triggers: plan a trip; trip to; find flights; cheap flights; hotels in; itinerary for; do i need a visa; what should i pack; weekend getaway; vacation plan; travel budget; train to
  kairo-summary: Ask dates, origin, budget, travellers and style; check visa/entry rules on official government sites; compare 3 transport and 3 stay options (total price, times, cancellation); build a day-by-day itinerary with travel times; save to Documents/Kairo/Travel/<trip>.md; booking or paying is L2 and needs an explicit yes.
---

# Travel planning

1. **Brief:** dates (flexible?), origin, travellers, budget, pace, interests,
   must-sees, accessibility needs.
2. **Entry rules:** visas, passport validity, transit rules and health
   requirements from official government or embassy sites (cite them; rules
   change).
3. **Getting there:** compare 3 options (price incl. bags/fees, duration,
   stops, departure times, cancellation). Mention trains/buses when competitive.
4. **Stay:** 3 options in the right neighbourhood (total price with taxes,
   reviews, cancellation policy, distance to plans).
5. **Itinerary:** day by day, morning/afternoon/evening, realistic travel
   times, one buffer block per day, rain alternatives, local transport tips.
6. **Extras:** weather for the dates, budget table, packing list, offline maps,
   emergency numbers.
7. **Save** the plan (`files.write` to `Documents/Kairo/Travel/<trip>.md`) and
   set reminders (check-in, visa deadlines).

Booking, paying or entering passport/card details is L2: show the exact
option and total, and wait for the owner's yes.
