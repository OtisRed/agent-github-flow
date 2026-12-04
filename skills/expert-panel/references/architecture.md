# Architecture

Name the decision and the state or responsibility it affects. Identify who owns it today and who should own it after the change. Find the smallest boundary where another component needs to interact with that owner.

For a migration, trace one representative operation through the handover. Check which owner accepts writes during the transition, where authority switches, and how to return to the previous owner without losing work. Challenge an extra layer if it only passes through the same decision.

Record the proposed owner and boundary, the observation that supports the choice, and the next check or handover action.
