"""Seed the admin-UI `staff` i18next namespace's van-stock copy (category='ui_staff', bare `van_stock_*` keys).

AdminUiTranslationService serves the `staff` namespace from category 'ui_staff' (rows stored as `ui_staff.<key>`,
served under the bare key); the Van stock page reads them as `t('staff:van_stock_...', 'fallback')`. English values
here MUST match the page's inline fallbacks byte for byte. This script and scripts/seed_ui_staff_translations.py feed
one namespace, so one key has one owning script: this one owns every `van_stock_*` key.

This task's rows: the vans refusals (`VEHICLE_*` codes are admin-only, so the page words them from this copy, never
from the backend's message) and the reasons a van cannot be taken out of service (`VEHICLE_HOLDS_STOCK`
`details.reason`, also each vans row's `deactivate_block_code`). Task 4: the ledger's refusals
(`STOCK_PRODUCT_NOT_ACCESSORY`, and `STOCK_ACTION_BLOCKED` `details.block_code` -> `van_stock_block_<code>`; each later
task seeds a block code when it first raises it). Task 9: the Count screen's refusals (`count_block`: `self_record`,
`vehicle_inactive`, `stop_under_way`, `transfer_pending`, `recount_pending`, `over_case_open`,
`count_lines_changed`). Task 11: the Load
form's refusals (`load_block`: `no_driver`, `open_case`, `count_required`, `handover_after_count`; the save's
`warehouse_short`). Task 12: the case decision's codes (`STOCK_CASE_NOT_FOUND`, `STOCK_CASE_SELF_DECISION`,
`STOCK_CHARGE_EVIDENCE_REQUIRED` -> `van_stock_error_<code>`) and `case_rules`' block codes (`STOCK_CASE_DECISION_BLOCKED`
`details.block_code` and each `blocked_decisions` entry -> `van_stock_case_block_<code>`, a family of its own: the same
code can read differently on a case than on a load). Task 16: `STOCK_OVERRIDE_FORBIDDEN` (the flag from a non-admin; its
`self_record` refusal reads `van_stock_block_self_record`). Task 39: the Van stock page's own labels (the stock tab,
the vans table, the Vans tab, the Delivery menu item `van_stock_nav`). Task 40: the stock actions' dialogs (Count,
Load, Take back, Receive, Write off), the Counts tab and the reason family `van_stock_reason_<value>` (every
receipt / write-off reason the overview publishes, and "charged", read through
admin_ui/src/components/vanStock/reasonText.js). Task 41: the Cases tab and its decision dialog, the Movements,
Transfers and Handovers tabs, and the value families of admin_ui/src/components/vanStock/stockWords.js (a case's
kind, decision and status, a movement's type and places, a transfer's status: one row per shared/enums.py value).
Task 43: the labels other pages show from this namespace: "Mark delivered anyway" and its confirmation (the Orders
page's and the Delivery page's Delivered refusal, admin_ui/src/components/orders/DeliveredRefusal.jsx) and the van
shortfall line (admin_ui/src/components/vanStock/VanShortfallLines.jsx: the dispatch row and the Orders page's edit
preview and apply); Bottle tracking's van column reads `van_stock_col_van`. Final fix wave: STOCK_NOT_ON_BOARD's
reasons (`details.reason` -> `van_stock_not_on_board_<reason>`: `no_driver`, `short` and every `StockNoVanReason`), the
`short` one listing `details.lines` through `van_stock_on_board_line`.
Later tasks add their own families here.

The page renders the five code families (`van_stock_error_<code>`, `van_stock_block_<block_code>`,
`van_stock_case_block_<block_code>`, `van_stock_vehicle_block_<reason>`, `van_stock_not_on_board_<reason>`) through ONE
helper,
admin_ui/src/components/vanStock/refusalText.js, which builds those keys from the refusal; every other key is a
literal `t('staff:van_stock_...', 'fallback')` call. tests/unit/test_van_stock_ui_translation_seed.py pins both.

Run inside the business_app container (scripts/ is not mounted, so pipe it in):
    docker compose exec -T business_app python - < scripts/seed_ui_van_stock_translations.py
"""

from business_app import create_app
from business_app.services.admin_ui_translation_service import AdminUiTranslationService

UI_STAFF_NAMESPACE = "staff"
UI_STAFF_CATEGORY = AdminUiTranslationService.category_for(UI_STAFF_NAMESPACE)

VAN_STOCK_TRANSLATIONS = {
    "en": {
        "van_stock_error_vehicle_not_found": "This van no longer exists",
        "van_stock_error_vehicle_name_taken": "Another van already has this name",
        "van_stock_error_vehicle_plate_taken": "Another van already has this plate number",
        "van_stock_vehicle_block_holds_units": "The van still holds units. Return them to the warehouse first",
        "van_stock_vehicle_block_open_trip": "A driver has an open trip on this van. Close the trip first",
        "van_stock_vehicle_block_transfer_pending": "A transfer to or from this van is waiting for an answer",
        "van_stock_vehicle_block_open_case": "This van has an open stock case. Decide it first",
        "van_stock_error_staff_driver_holds_stock": "This driver still has van stock business: units on his van, a pending transfer or an open case. Settle it first",
        "van_stock_error_stock_product_not_accessory": "Only accessories are kept as van stock",
        "van_stock_block_balance_below_zero": "There are not that many units there",
        "van_stock_error_stock_product_not_found": "This product no longer exists",
        "van_stock_block_idempotency_key_reused": "This was already recorded with different numbers. Reload the page",
        "van_stock_block_self_record": "You drive or ride in this van, so another office person must do this",
        "van_stock_block_vehicle_inactive": "This van is out of service",
        "van_stock_block_stop_under_way": "A driver on this van is on the way to a stop with an accessory. Wait until he delivers it",
        "van_stock_block_transfer_pending": "A transfer to or from this van is waiting for an answer",
        "van_stock_block_recount_pending": "The driver disagreed with the last count. It waits for a recount",
        "van_stock_block_over_case_open": "An earlier count found more than the record and its case is not decided yet. Decide it before counting again",
        "van_stock_block_count_lines_changed": "The list of accessories has changed. Reload the page and count again",
        "van_stock_block_recount_by_counter": "You made this count. A second office person must recount it",
        "van_stock_block_not_disputed": "This count is not waiting for a recount",
        "van_stock_block_no_driver": "No driver answers for this van. A driver must open a trip on it first",
        "van_stock_block_open_case": "This van or its driver has an open stock case. Decide it first",
        "van_stock_block_count_required": "Count the van first: the load follows a count with nothing moved since",
        "van_stock_block_handover_after_count": "Another driver took the van after the count. Count it again",
        "van_stock_block_warehouse_short": "The warehouse does not hold that many",
        "van_stock_error_stock_case_not_found": "This case no longer exists. Reload the page",
        "van_stock_error_stock_case_self_decision": "This case is about you, so another manager or an admin must decide it",
        "van_stock_error_stock_charge_evidence_required": "A charge needs the driver's written explanation, or a note naming who witnessed that he refused to give one",
        "van_stock_error_stock_override_forbidden": "Only an admin can mark this delivered without the units on record",
        "van_stock_case_block_not_open": "This case is already decided",
        "van_stock_case_block_decision_not_allowed": "This decision is not possible for this kind of case",
        "van_stock_case_block_waiting_for_answer": "The driver has not answered the count yet. Wait for his answer or a day after the count, or close the count without an answer",
        "van_stock_case_block_warehouse_short": "The warehouse does not hold that many",
        "van_stock_case_block_sending_van_short": "The van the units come off does not have that many free units",
        "van_stock_case_block_no_driver": "There is no driver to charge, or no driver answers for the van to confirm the correction",
        "van_stock_case_block_charge_deadline_passed": "The charge deadline has passed. The shortage can still be written off",
        "van_stock_case_block_admin_only": "Only an admin can write off warehouse stock",
        "van_stock_case_block_self_decision": "You are named in this case, or you counted or recorded it. Another manager or an admin must decide it",
        # Task 39: the page's own labels (the stock tab, the vans table, the Vans tab, the menu item).
        "van_stock_nav": "Van stock",
        "van_stock_page_title": "Van stock",
        "van_stock_tab_stock": "Stock",
        "van_stock_vans_label": "Vans",
        "van_stock_load_failed": "Could not load van stock",
        "van_stock_products_title": "Accessories",
        "van_stock_no_accessories": "No accessories yet",
        "van_stock_col_product": "Product",
        "van_stock_col_warehouse": "Warehouse",
        "van_stock_col_on_vans": "On vans",
        "van_stock_col_in_transit": "In transit",
        "van_stock_col_in_cases": "In cases",
        "van_stock_col_on_open_orders": "On open orders",
        "van_stock_col_available": "Available",
        "van_stock_col_alert_at": "Alert at",
        "van_stock_over_promised": "Over-promised",
        "van_stock_warehouse_title": "Warehouse",
        "van_stock_col_van": "Van",
        "van_stock_col_accountable": "Accountable driver",
        "van_stock_accountable_since": "since {{date}}",
        "van_stock_no_accountable": "Nobody answers for this van",
        "van_stock_col_open_trip": "Open trip",
        "van_stock_open_trip": "Trip #{{id}}: {{crew}}",
        "van_stock_no_open_trip": "No open trip",
        "van_stock_col_on_board": "On board",
        "van_stock_line": "{{name}}: {{balance}} · free {{free}}",
        "van_stock_nothing_on_board": "Nothing on board",
        "van_stock_col_last_count": "Last count",
        "van_stock_never_counted": "Never counted",
        "van_stock_count_matched": "Matched the record",
        "van_stock_count_differed": "Differed from the record",
        "van_stock_count_agreed": "Driver agreed",
        "van_stock_count_disagreed": "Driver disagreed",
        "van_stock_count_no_answer": "No answer from the driver",
        "van_stock_col_open_cases": "Open cases",
        "van_stock_col_pending_transfers": "Pending transfers",
        "van_stock_no_vans": "No vans in service",
        "van_stock_col_actions": "Actions",
        "van_stock_vans_add": "Add van",
        "van_stock_vans_col_name": "Name",
        "van_stock_vans_col_plate": "Plate number",
        "van_stock_vans_col_status": "Status",
        "van_stock_vans_active": "In service",
        "van_stock_vans_inactive": "Out of service",
        "van_stock_vans_edit": "Edit",
        "van_stock_vans_deactivate": "Take out of service",
        "van_stock_vans_deactivate_confirm": "Take this van out of service?",
        "van_stock_vans_deactivate_ok": "Yes, take it out",
        "van_stock_vans_cancel": "Cancel",
        "van_stock_vans_cannot_deactivate": "This van cannot be taken out of service now",
        "van_stock_vans_create_title": "New van",
        "van_stock_vans_edit_title": "Edit van",
        "van_stock_vans_name_required": "Enter the van's name",
        "van_stock_vans_save": "Save",
        "van_stock_vans_saved": "Van saved",
        "van_stock_vans_deactivated": "Van taken out of service",
        "van_stock_vans_empty": "No vans yet",
        # Task 40: the stock actions (Count, Load, Take back, Receive, Write off) and the Counts tab. The
        # `van_stock_reason_*` rows are a family: one per reason the overview publishes (`stockReasonText`).
        "van_stock_tab_counts": "Counts",
        "van_stock_action_load": "Load",
        "van_stock_action_take_back": "Take back",
        "van_stock_action_count": "Count",
        "van_stock_action_receive": "Receive",
        "van_stock_action_write_off": "Write off",
        "van_stock_check_again": "Check again",
        "van_stock_close": "Close",
        "van_stock_col_quantity": "Quantity",
        "van_stock_col_reason": "Reason",
        "van_stock_col_note": "Note",
        "van_stock_count_van_title": "Count {{van}}",
        "van_stock_count_warehouse_title": "Count the warehouse",
        "van_stock_count_hint": "Count what is there and type every number, 0 for none. The record shows only after you save.",
        "van_stock_count_cannot": "This count cannot be made now",
        "van_stock_count_required": "Type the number you counted, 0 if there is none",
        "van_stock_count_save": "Save count",
        "van_stock_count_save_and_continue": "Save and continue",
        "van_stock_load_count_title": "Load {{van}} · step 1 of 2: count",
        "van_stock_load_count_hint": "First count what is already on the van, before you put anything in it. Type 0 if there is none. You type what you load on the next step.",
        "van_stock_count_col_counted": "Counted",
        "van_stock_count_col_expected": "On record",
        "van_stock_count_col_difference": "Difference",
        "van_stock_count_cases_opened": "Cases opened: {{n}}",
        "van_stock_count_no_cases": "No case opened",
        "van_stock_count_kind_office": "Office count",
        "van_stock_count_kind_handover": "Handover count",
        "van_stock_count_kind_recount": "Recount",
        "van_stock_load_title": "Load {{van}}",
        "van_stock_load_hint": "Type how many of each go onto the van. The driver is asked to confirm the load.",
        "van_stock_load_cannot": "This van cannot be loaded now",
        "van_stock_load_count_differed": "The count differed from the record",
        "van_stock_load_col_on_van": "On the van after the count",
        "van_stock_load_col_todays_need": "Today's orders need",
        "van_stock_loaded": "Loaded. The driver is asked to confirm it",
        "van_stock_take_back_title": "Take back from {{van}}",
        "van_stock_take_back_hint": "Type what you took off the van. It goes back to the warehouse at once; the driver is asked to confirm.",
        "van_stock_taken_back": "Taken back to the warehouse",
        "van_stock_receive_title": "Receive into the warehouse",
        "van_stock_received": "Received into the warehouse",
        "van_stock_write_off_title": "Write off warehouse stock",
        "van_stock_write_off_hint": "Written off at today's catalogue price.",
        "van_stock_written_off": "Written off",
        "van_stock_pick_product": "Choose the product",
        "van_stock_pick_reason": "Choose the reason",
        "van_stock_quantity_required": "Type how many, at least 1",
        "van_stock_reason_supplier": "From a supplier",
        "van_stock_reason_already_in_stock": "Already on the shelf",
        "van_stock_reason_damaged": "Damaged",
        "van_stock_reason_lost": "Lost",
        "van_stock_reason_theft_reported": "Theft reported",
        "van_stock_reason_entry_error": "Entry error",
        "van_stock_counts_col_when": "When",
        "van_stock_counts_col_place": "Place",
        "van_stock_counts_col_kind": "Kind",
        "van_stock_counts_col_counter": "Counted by",
        "van_stock_counts_col_answer": "Driver's answer",
        "van_stock_counts_col_cases": "Cases",
        "van_stock_counts_empty": "No counts yet",
        "van_stock_counts_facts": "{{kind}} · {{date}} · by {{name}}",
        "van_stock_counts_linked_title": "Count #{{id}}",
        "van_stock_counts_linked_missing": "This count was not found",
        # Task 41: the Cases (decision dialog), Movements, Transfers and Handovers tabs, and the value families read
        # through admin_ui/src/components/vanStock/stockWords.js: `van_stock_case_kind_`, `van_stock_decision_`,
        # `van_stock_case_status_`, `van_stock_movement_`, `van_stock_place_`, `van_stock_transfer_status_` (one row
        # per shared/enums.py value).
        "van_stock_tab_handovers": "Handovers",
        "van_stock_tab_movements": "Movements",
        "van_stock_tab_cases": "Cases",
        "van_stock_tab_transfers": "Transfers",
        "van_stock_reason_charged": "Charged to the driver",
        "van_stock_reason_delivered_unrecorded": "Delivered without a recorded unit",
        "van_stock_counts_flagged_own_recount": "Admin recounted his own count: flagged",
        "van_stock_cases_col_driver": "Driver",
        "van_stock_cases_col_discovered": "Discovered",
        "van_stock_cases_col_value": "Value",
        "van_stock_cases_col_deadline": "Charge deadline",
        "van_stock_cases_open": "Open",
        "van_stock_cases_linked_missing": "This case was not found",
        "van_stock_cases_month": "Decision month",
        "van_stock_cases_charged_total": "Charged total: {{total}}",
        "van_stock_cases_empty": "No cases",
        "van_stock_cases_flagged_self": "Decided by someone the case names: flagged",
        "van_stock_cases_superseded_text": "Closed by itself: the driver disagreed with the count, so its units went back on the van and the recount decides",
        "van_stock_decide_title": "Case #{{id}} · {{kind}}",
        "van_stock_decide_opened_by": "Opened by",
        "van_stock_decide_explanation": "Explanation",
        "van_stock_decide_no_explanation": "No written explanation yet",
        "van_stock_decide_unit_price": "Unit price on the day found",
        "van_stock_decide_deadline_left": "{{date}} · {{days}} days left",
        "van_stock_decide_salary_cap": "The accountant applies the one-month-salary limit when taking this from pay.",
        "van_stock_decide_lawyer": "Over one month since discovery: check with the lawyer before recovering by order.",
        "van_stock_decide_decision": "Decision",
        "van_stock_decide_pick": "Choose the decision",
        "van_stock_decide_blocked": "Not possible now",
        "van_stock_effect_warehouse_to_van": "Moves {{n}} from the warehouse to the van. The total stays the same",
        "van_stock_effect_van_added": "Adds {{n}} to the van and to the total. Nothing is taken from the warehouse",
        "van_stock_effect_warehouse_added": "Adds {{n}} to the warehouse and to the total",
        "van_stock_effect_warehouse_taken": "Takes {{n}} off the warehouse and the total",
        "van_stock_effect_none": "The stock on record does not change",
        "van_stock_decide_quantity": "The right number",
        "van_stock_decide_quantity_required": "Type the right number",
        "van_stock_decide_witness": "Witness of the refusal",
        "van_stock_decide_witness_hint": "Only when the driver gave no written explanation: name who witnessed that he refused to give one.",
        "van_stock_decide_note_required": "Write a note: every decision needs one",
        "van_stock_decide_save": "Save decision",
        "van_stock_decided": "Decision saved",
        "van_stock_decide_charge_amount": "Charged",
        "van_stock_decide_decided_by": "Decided by",
        "van_stock_movements_col_type": "Type",
        "van_stock_movements_col_route": "From → to",
        "van_stock_movements_col_drivers": "Drivers",
        "van_stock_movements_col_actor": "Recorded by",
        "van_stock_movements_col_refs": "Records",
        "van_stock_movements_flagged": "Recorded by someone it concerns: flagged",
        "van_stock_movements_ref_order": "Order #{{id}}",
        "van_stock_movements_ref_count": "Count #{{id}}",
        "van_stock_movements_ref_case": "Case #{{id}}",
        "van_stock_movements_ref_transfer": "Transfer #{{id}}",
        "van_stock_movements_ref_load": "Load #{{id}}",
        "van_stock_movements_empty": "No movements yet",
        "van_stock_counts_col_result": "Result",
        "van_stock_transfers_col_sent": "Sent",
        "van_stock_transfers_col_people": "From → to",
        "van_stock_transfers_col_waiting": "Waiting / answered",
        "van_stock_transfers_status": "Transfer status",
        "van_stock_transfers_age_hours": "{{n}} h",
        "van_stock_transfers_age_days": "{{n}} d",
        "van_stock_transfers_line_sent": "{{name}}: sent {{sent}}",
        "van_stock_transfers_line_counted": "{{name}}: sent {{sent}} · received {{counted}}",
        "van_stock_transfers_alerted": "Slack was told",
        "van_stock_transfers_linked_title": "Transfer #{{id}}",
        "van_stock_transfers_linked_missing": "This transfer was not found",
        "van_stock_transfers_empty": "No transfers yet",
        "van_stock_handovers_col_started": "Trip opened",
        "van_stock_handovers_col_driver": "Took the van",
        "van_stock_handovers_col_previous": "After",
        "van_stock_handovers_col_count": "Handover count",
        "van_stock_handovers_nothing_on_record": "Nothing on record: no count was asked",
        "van_stock_handovers_empty": "No handovers yet",
        "van_stock_case_kind_van_short": "Van count short",
        "van_stock_case_kind_van_over": "Van count over",
        "van_stock_case_kind_load_disputed": "Load disputed",
        "van_stock_case_kind_delivered_unrecorded": "Delivered without a recorded unit",
        "van_stock_case_kind_transfer_short": "Transfer short",
        "van_stock_case_kind_transfer_over": "Transfer over",
        "van_stock_case_kind_warehouse_short": "Warehouse count short",
        "van_stock_case_kind_warehouse_over": "Warehouse count over",
        "van_stock_decision_found": "Found",
        "van_stock_decision_counting_error": "Counting error",
        "van_stock_decision_charge": "Charge the driver",
        "van_stock_decision_write_off": "Write off with a reason",
        "van_stock_decision_load_not_recorded": "Load was not recorded",
        "van_stock_decision_not_company_stock": "Not company stock",
        "van_stock_decision_recorded_right": "Recorded right",
        "van_stock_decision_corrected": "Correct to N",
        "van_stock_decision_back_to_sender": "Back to the sending van",
        "van_stock_decision_receiver_has_them": "The receiving van has them",
        "van_stock_decision_superseded": "Superseded",
        "van_stock_case_status_open": "Open",
        "van_stock_case_status_decided": "Decided",
        "van_stock_case_status_superseded": "Superseded",
        "van_stock_movement_receipt": "Receipt",
        "van_stock_movement_found": "Found",
        "van_stock_movement_load": "Load",
        "van_stock_movement_return": "Return",
        "van_stock_movement_delivery": "Delivery",
        "van_stock_movement_to_case": "Into a case",
        "van_stock_movement_from_case": "Out of a case",
        "van_stock_movement_write_off": "Write-off",
        "van_stock_movement_correction": "Correction",
        "van_stock_movement_transfer_send": "Transfer sent",
        "van_stock_movement_transfer_receive": "Transfer received",
        "van_stock_movement_transfer_return": "Transfer returned",
        "van_stock_place_warehouse": "Warehouse",
        "van_stock_place_vehicle": "Van",
        "van_stock_place_transit": "In transit",
        "van_stock_place_case": "Case",
        "van_stock_place_order": "Order",
        "van_stock_place_outside": "Outside",
        "van_stock_place_written_off": "Written off",
        "van_stock_place_unplaced": "No van",
        "van_stock_transfer_status_pending": "Waiting for an answer",
        "van_stock_transfer_status_received": "Received",
        "van_stock_transfer_status_different": "Received with a difference",
        "van_stock_transfer_status_rejected": "Rejected",
        "van_stock_transfer_status_cancelled": "Cancelled",
        "van_stock_mark_delivered_anyway": "Mark delivered anyway",
        "van_stock_mark_delivered_anyway_confirm": "Mark this order delivered anyway? The missing units are recorded as found, a case is opened for the delivery without recorded units, and the office is alerted.",
        "van_stock_mark_delivered_anyway_ok": "Yes, mark delivered",
        "van_stock_shortfall_line": "🚚 Needs: {{needed}} × {{product}} · free: {{free}}",
        "van_stock_not_on_board_no_driver": "Assign a driver first",
        "van_stock_not_on_board_short": "The van does not hold the units this order needs: {{lines}}",
        "van_stock_not_on_board_no_trip": "The driver is on no open trip, so he has no van to deliver these units from",
        "van_stock_not_on_board_trip_no_vehicle": "The driver's trip was opened without a van, so he has no van to deliver these units from",
        "van_stock_not_on_board_trip_reopened": "The driver is on an old trip that was reopened, so he has no van to deliver these units from",
        "van_stock_on_board_line": "{{needed}} × {{product}} needed, {{on_board}} on the van",
        # The office settles what a driver has not answered (spec 2026-12-16 §5.4).
        "van_stock_cancel_transfer": "Cancel transfer",
        "van_stock_cancel_transfer_text": "The units go back to {{name}}'s van. Both drivers get a message.",
        "van_stock_transfer_cancelled": "Transfer cancelled",
        "van_stock_office_cancelled_by": "Cancelled by the office: {{name}}. {{reason}}",
        "van_stock_close_answer": "Close without an answer",
        "van_stock_close_answer_text": "{{name}} can no longer answer this count. You can decide its cases now. A charge still needs evidence.",
        "van_stock_answer_closed": "Count closed without an answer",
        "van_stock_answer_closed_by": "Closed without an answer: {{name}}. {{reason}}",
        "van_stock_error_stock_answer_stale": "This was already answered or closed. The list is up to date now.",
        "van_stock_error_stock_transfer_not_found": "This transfer no longer exists",
        "van_stock_error_stock_count_not_found": "This count no longer exists",
    },
    "uz": {
        "van_stock_error_vehicle_not_found": "Bu mashina endi mavjud emas",  # NATIVE-READ
        "van_stock_error_vehicle_name_taken": "Boshqa mashinada bu nom allaqachon bor",  # NATIVE-READ
        "van_stock_error_vehicle_plate_taken": "Boshqa mashinada bu davlat raqami allaqachon bor",  # NATIVE-READ
        "van_stock_vehicle_block_holds_units": "Mashinada hali tovar bor. Avval uni omborga qaytaring",  # NATIVE-READ
        "van_stock_vehicle_block_open_trip": "Bu mashinada haydovchining ochiq reysi bor. Avval reysni yoping",  # NATIVE-READ
        "van_stock_vehicle_block_transfer_pending": "Bu mashinaga yoki mashinadan o'tkazma javob kutmoqda",  # NATIVE-READ
        "van_stock_vehicle_block_open_case": "Bu mashinada ochiq zaxira holati bor. Avval qaror qiling",  # NATIVE-READ
        "van_stock_error_staff_driver_holds_stock": "Haydovchida hali mashina tovari bor: mashinasida tovar, kutilayotgan o'tkazma yoki ochiq holat. Avval uni hal qiling",  # NATIVE-READ
        "van_stock_error_stock_product_not_accessory": "Mashina zaxirasida faqat aksessuarlar hisoblanadi",  # NATIVE-READ
        "van_stock_block_balance_below_zero": "U yerda buncha dona yo'q",  # NATIVE-READ
        "van_stock_error_stock_product_not_found": "Bu mahsulot endi mavjud emas",  # NATIVE-READ
        "van_stock_block_idempotency_key_reused": "Bu boshqa sonlar bilan allaqachon yozilgan. Sahifani yangilang",  # NATIVE-READ
        "van_stock_block_self_record": "Siz bu mashinani haydaysiz yoki unda yurasiz, shuning uchun buni boshqa ofis xodimi qilishi kerak",  # NATIVE-READ
        "van_stock_block_vehicle_inactive": "Bu mashina ishdan chiqarilgan",  # NATIVE-READ
        "van_stock_block_stop_under_way": "Bu mashinadagi haydovchi aksessuar bilan manzilga yo'lda. U yetkazib berguncha kuting",  # NATIVE-READ
        "van_stock_block_transfer_pending": "Bu mashinaga yoki mashinadan o'tkazma javob kutmoqda",  # NATIVE-READ
        "van_stock_block_recount_pending": "Haydovchi oxirgi sanoqqa rozi bo'lmadi. Qayta sanash kutilmoqda",  # NATIVE-READ
        "van_stock_block_over_case_open": "Oldingi sanoqda qayddagidan ko'p topilgan va u holat bo'yicha hali qaror yo'q. Qayta sanashdan oldin qaror qiling",  # NATIVE-READ
        "van_stock_block_count_lines_changed": "Aksessuarlar ro'yxati o'zgardi. Sahifani yangilang va qaytadan sanang",  # NATIVE-READ
        "van_stock_block_recount_by_counter": "Bu sanoqni siz qilgansiz. Uni boshqa ofis xodimi qayta sanashi kerak",  # NATIVE-READ
        "van_stock_block_not_disputed": "Bu sanoq qayta sanashni kutmayapti",  # NATIVE-READ
        "van_stock_block_no_driver": "Bu mashina uchun javobgar haydovchi yo'q. Avval haydovchi unda reys ochishi kerak",  # NATIVE-READ
        "van_stock_block_open_case": "Bu mashina yoki uning haydovchisida ochiq zaxira holati bor. Avval qaror qiling",  # NATIVE-READ
        "van_stock_block_count_required": "Avval mashinani sanang: yuklama sanoqdan keyin, hech narsa o'zgarmagan bo'lsa qilinadi",  # NATIVE-READ
        "van_stock_block_handover_after_count": "Sanoqdan keyin mashinani boshqa haydovchi oldi. Uni qaytadan sanang",  # NATIVE-READ
        "van_stock_block_warehouse_short": "Omborda buncha dona yo'q",  # NATIVE-READ
        "van_stock_error_stock_case_not_found": "Bu holat endi mavjud emas. Sahifani yangilang",  # NATIVE-READ
        "van_stock_error_stock_case_self_decision": "Bu holat siz haqingizda, shuning uchun qarorni boshqa menejer yoki admin qilishi kerak",  # NATIVE-READ
        "van_stock_error_stock_charge_evidence_required": "Haydovchidan undirish uchun uning yozma tushuntirishi yoki u tushuntirish berishdan bosh tortganiga kim guvoh bo'lganini yozgan izoh kerak",  # NATIVE-READ
        "van_stock_error_stock_override_forbidden": "Mashinada qayd etilgan dona bo'lmasa, buyurtmani faqat admin baribir yetkazilgan deb belgilay oladi",  # NATIVE-READ
        "van_stock_case_block_not_open": "Bu holat bo'yicha allaqachon qaror qilingan",  # NATIVE-READ
        "van_stock_case_block_decision_not_allowed": "Bu turdagi holat uchun bunday qaror qilib bo'lmaydi",  # NATIVE-READ
        "van_stock_case_block_waiting_for_answer": "Haydovchi hali sanoqqa javob bermadi. Uning javobini yoki sanoqdan keyin bir kun o'tishini kuting yoki sanoqni javobsiz yoping",  # NATIVE-READ
        "van_stock_case_block_warehouse_short": "Omborda buncha dona yo'q",  # NATIVE-READ
        "van_stock_case_block_sending_van_short": "Tovar olinadigan mashinada buncha bo'sh dona yo'q",  # NATIVE-READ
        "van_stock_case_block_no_driver": "Undiriladigan haydovchi yo'q yoki tuzatishni tasdiqlaydigan, mashina uchun javobgar haydovchi yo'q",  # NATIVE-READ
        "van_stock_case_block_charge_deadline_passed": "Undirish muddati o'tib ketdi. Kamomadni hisobdan chiqarish mumkin",  # NATIVE-READ
        "van_stock_case_block_admin_only": "Ombordagi tovarni faqat admin hisobdan chiqara oladi",  # NATIVE-READ
        "van_stock_case_block_self_decision": "Bu holatda siz ko'rsatilgansiz yoki uni siz sanagansiz yoki qayd qilgansiz. Qarorni boshqa menejer yoki admin qilishi kerak",  # NATIVE-READ
        # Task 39: the page's own labels (the stock tab, the vans table, the Vans tab, the menu item).
        "van_stock_nav": "Mashinalardagi tovar",  # NATIVE-READ
        "van_stock_page_title": "Mashinalardagi tovar",  # NATIVE-READ
        "van_stock_tab_stock": "Zaxira",  # NATIVE-READ
        "van_stock_vans_label": "Mashinalar",  # NATIVE-READ
        "van_stock_load_failed": "Mashinalardagi tovarni yuklab bo'lmadi",  # NATIVE-READ
        "van_stock_products_title": "Aksessuarlar",  # NATIVE-READ
        "van_stock_no_accessories": "Hali aksessuarlar yo'q",  # NATIVE-READ
        "van_stock_col_product": "Mahsulot",  # NATIVE-READ
        "van_stock_col_warehouse": "Ombor",  # NATIVE-READ
        "van_stock_col_on_vans": "Mashinalarda",  # NATIVE-READ
        "van_stock_col_in_transit": "Yo'lda",  # NATIVE-READ
        "van_stock_col_in_cases": "Holatlarda",  # NATIVE-READ
        "van_stock_col_on_open_orders": "Ochiq buyurtmalarda",  # NATIVE-READ
        "van_stock_col_available": "Mavjud",  # NATIVE-READ
        "van_stock_col_alert_at": "Ogohlantirish chegarasi",  # NATIVE-READ
        "van_stock_over_promised": "Mavjuddan ko'p va'da qilingan",  # NATIVE-READ
        "van_stock_warehouse_title": "Ombor",  # NATIVE-READ
        "van_stock_col_van": "Mashina",  # NATIVE-READ
        "van_stock_col_accountable": "Javobgar haydovchi",  # NATIVE-READ
        "van_stock_accountable_since": "{{date}} dan beri",  # NATIVE-READ
        "van_stock_no_accountable": "Bu mashina uchun hech kim javobgar emas",  # NATIVE-READ
        "van_stock_col_open_trip": "Ochiq reys",  # NATIVE-READ
        "van_stock_open_trip": "Reys #{{id}}: {{crew}}",  # NATIVE-READ
        "van_stock_no_open_trip": "Ochiq reys yo'q",  # NATIVE-READ
        "van_stock_col_on_board": "Mashinada",  # NATIVE-READ
        "van_stock_line": "{{name}}: {{balance}} · bo'sh {{free}}",  # NATIVE-READ
        "van_stock_nothing_on_board": "Mashinada hech narsa yo'q",  # NATIVE-READ
        "van_stock_col_last_count": "Oxirgi sanoq",  # NATIVE-READ
        "van_stock_never_counted": "Hali sanalmagan",  # NATIVE-READ
        "van_stock_count_matched": "Hisobga mos keldi",  # NATIVE-READ
        "van_stock_count_differed": "Hisobdan farq qildi",  # NATIVE-READ
        "van_stock_count_agreed": "Haydovchi rozi bo'ldi",  # NATIVE-READ
        "van_stock_count_disagreed": "Haydovchi rozi bo'lmadi",  # NATIVE-READ
        "van_stock_count_no_answer": "Haydovchidan javob yo'q",  # NATIVE-READ
        "van_stock_col_open_cases": "Ochiq holatlar",  # NATIVE-READ
        "van_stock_col_pending_transfers": "Kutilayotgan o'tkazmalar",  # NATIVE-READ
        "van_stock_no_vans": "Ishlayotgan mashina yo'q",  # NATIVE-READ
        "van_stock_col_actions": "Amallar",  # NATIVE-READ
        "van_stock_vans_add": "Mashina qo'shish",  # NATIVE-READ
        "van_stock_vans_col_name": "Nomi",  # NATIVE-READ
        "van_stock_vans_col_plate": "Davlat raqami",  # NATIVE-READ
        "van_stock_vans_col_status": "Holati",  # NATIVE-READ
        "van_stock_vans_active": "Ishda",  # NATIVE-READ
        "van_stock_vans_inactive": "Ishdan chiqarilgan",  # NATIVE-READ
        "van_stock_vans_edit": "Tahrirlash",  # NATIVE-READ
        "van_stock_vans_deactivate": "Ishdan chiqarish",  # NATIVE-READ
        "van_stock_vans_deactivate_confirm": "Bu mashinani ishdan chiqarasizmi?",  # NATIVE-READ
        "van_stock_vans_deactivate_ok": "Ha, chiqarish",  # NATIVE-READ
        "van_stock_vans_cancel": "Bekor qilish",  # NATIVE-READ
        "van_stock_vans_cannot_deactivate": "Bu mashinani hozir ishdan chiqarib bo'lmaydi",  # NATIVE-READ
        "van_stock_vans_create_title": "Yangi mashina",  # NATIVE-READ
        "van_stock_vans_edit_title": "Mashinani tahrirlash",  # NATIVE-READ
        "van_stock_vans_name_required": "Mashina nomini kiriting",  # NATIVE-READ
        "van_stock_vans_save": "Saqlash",  # NATIVE-READ
        "van_stock_vans_saved": "Mashina saqlandi",  # NATIVE-READ
        "van_stock_vans_deactivated": "Mashina ishdan chiqarildi",  # NATIVE-READ
        "van_stock_vans_empty": "Hali mashinalar yo'q",  # NATIVE-READ
        # Task 40: the stock actions (Count, Load, Take back, Receive, Write off) and the Counts tab. The
        # `van_stock_reason_*` rows are a family: one per reason the overview publishes (`stockReasonText`).
        "van_stock_tab_counts": "Sanoqlar",  # NATIVE-READ
        "van_stock_action_load": "Yuklash",  # NATIVE-READ
        "van_stock_action_take_back": "Qaytarib olish",  # NATIVE-READ
        "van_stock_action_count": "Sanash",  # NATIVE-READ
        "van_stock_action_receive": "Qabul qilish",  # NATIVE-READ
        "van_stock_action_write_off": "Hisobdan chiqarish",  # NATIVE-READ
        "van_stock_check_again": "Qayta tekshirish",  # NATIVE-READ
        "van_stock_close": "Yopish",  # NATIVE-READ
        "van_stock_col_quantity": "Soni",  # NATIVE-READ
        "van_stock_col_reason": "Sabab",  # NATIVE-READ
        "van_stock_col_note": "Izoh",  # NATIVE-READ
        "van_stock_count_van_title": "{{van}} ni sanash",  # NATIVE-READ
        "van_stock_count_warehouse_title": "Omborni sanash",  # NATIVE-READ
        "van_stock_count_hint": "Bor narsani sanab, har bir sonni yozing, yo'q bo'lsa 0. Qayddagi son faqat saqlagandan keyin ko'rsatiladi.",  # NATIVE-READ
        "van_stock_count_cannot": "Bu sanoqni hozir qilib bo'lmaydi",  # NATIVE-READ
        "van_stock_count_required": "Sanagan soningizni yozing, yo'q bo'lsa 0",  # NATIVE-READ
        "van_stock_count_save": "Sanoqni saqlash",  # NATIVE-READ
        "van_stock_count_save_and_continue": "Saqlash va davom etish",  # NATIVE-READ
        "van_stock_load_count_title": "{{van}} ga yuklash · 1-qadam (jami 2): sanash",  # NATIVE-READ
        "van_stock_load_count_hint": "Avval mashinaga hech narsa qo'ymasdan, unda hozir borini sanang. Yo'q bo'lsa 0 yozing. Yuklanadigan sonni keyingi qadamda yozasiz.",  # NATIVE-READ
        "van_stock_count_col_counted": "Sanaldi",  # NATIVE-READ
        "van_stock_count_col_expected": "Qaydda",  # NATIVE-READ
        "van_stock_count_col_difference": "Farq",  # NATIVE-READ
        "van_stock_count_cases_opened": "Ochilgan holatlar: {{n}}",  # NATIVE-READ
        "van_stock_count_no_cases": "Holat ochilmadi",  # NATIVE-READ
        "van_stock_count_kind_office": "Ofis sanog'i",  # NATIVE-READ
        "van_stock_count_kind_handover": "Topshirish sanog'i",  # NATIVE-READ
        "van_stock_count_kind_recount": "Qayta sanash",  # NATIVE-READ
        "van_stock_load_title": "{{van}} ga yuklash",  # NATIVE-READ
        "van_stock_load_hint": "Mashinaga har biridan nechta yuklanishini yozing. Haydovchidan yuklamani tasdiqlash so'raladi.",  # NATIVE-READ
        "van_stock_load_cannot": "Bu mashinaga hozir yuklab bo'lmaydi",  # NATIVE-READ
        "van_stock_load_count_differed": "Sanoq qayddan farq qildi",  # NATIVE-READ
        "van_stock_load_col_on_van": "Sanoqdan keyin mashinada",  # NATIVE-READ
        "van_stock_load_col_todays_need": "Bugungi buyurtmalarga kerak",  # NATIVE-READ
        "van_stock_loaded": "Yuklandi. Haydovchidan tasdiqlash so'raldi",  # NATIVE-READ
        "van_stock_take_back_title": "{{van}} dan qaytarib olish",  # NATIVE-READ
        "van_stock_take_back_hint": "Mashinadan olgan narsangizni yozing. U darhol omborga qaytadi; haydovchidan tasdiqlash so'raladi.",  # NATIVE-READ
        "van_stock_taken_back": "Omborga qaytarib olindi",  # NATIVE-READ
        "van_stock_receive_title": "Omborga qabul qilish",  # NATIVE-READ
        "van_stock_received": "Omborga qabul qilindi",  # NATIVE-READ
        "van_stock_write_off_title": "Ombordagi tovarni hisobdan chiqarish",  # NATIVE-READ
        "van_stock_write_off_hint": "Bugungi katalog narxida hisobdan chiqariladi.",  # NATIVE-READ
        "van_stock_written_off": "Hisobdan chiqarildi",  # NATIVE-READ
        "van_stock_pick_product": "Mahsulotni tanlang",  # NATIVE-READ
        "van_stock_pick_reason": "Sababni tanlang",  # NATIVE-READ
        "van_stock_quantity_required": "Nechtaligini yozing, kamida 1",  # NATIVE-READ
        "van_stock_reason_supplier": "Yetkazib beruvchidan",  # NATIVE-READ
        "van_stock_reason_already_in_stock": "Allaqachon tokchada bor edi",  # NATIVE-READ
        "van_stock_reason_damaged": "Shikastlangan",  # NATIVE-READ
        "van_stock_reason_lost": "Yo'qolgan",  # NATIVE-READ
        "van_stock_reason_theft_reported": "O'g'irlik haqida xabar berilgan",  # NATIVE-READ
        "van_stock_reason_entry_error": "Kiritishdagi xato",  # NATIVE-READ
        "van_stock_counts_col_when": "Qachon",  # NATIVE-READ
        "van_stock_counts_col_place": "Joy",  # NATIVE-READ
        "van_stock_counts_col_kind": "Turi",  # NATIVE-READ
        "van_stock_counts_col_counter": "Kim sanadi",  # NATIVE-READ
        "van_stock_counts_col_answer": "Haydovchi javobi",  # NATIVE-READ
        "van_stock_counts_col_cases": "Holatlar",  # NATIVE-READ
        "van_stock_counts_empty": "Hali sanoqlar yo'q",  # NATIVE-READ
        "van_stock_counts_facts": "{{kind}} · {{date}} · {{name}} sanadi",  # NATIVE-READ
        "van_stock_counts_linked_title": "Sanoq #{{id}}",  # NATIVE-READ
        "van_stock_counts_linked_missing": "Bu sanoq topilmadi",  # NATIVE-READ
        "van_stock_tab_handovers": "Topshirishlar",  # NATIVE-READ
        "van_stock_tab_movements": "Harakatlar",  # NATIVE-READ
        "van_stock_tab_cases": "Holatlar",  # NATIVE-READ
        "van_stock_tab_transfers": "O'tkazmalar",  # NATIVE-READ
        "van_stock_reason_charged": "Haydovchidan undirildi",  # NATIVE-READ
        "van_stock_reason_delivered_unrecorded": "Qaydsiz dona yetkazilgan",  # NATIVE-READ
        "van_stock_counts_flagged_own_recount": "Admin o'z sanog'ini qayta sanadi: belgilangan",  # NATIVE-READ
        "van_stock_cases_col_driver": "Haydovchi",  # NATIVE-READ
        "van_stock_cases_col_discovered": "Aniqlangan",  # NATIVE-READ
        "van_stock_cases_col_value": "Qiymati",  # NATIVE-READ
        "van_stock_cases_col_deadline": "Undirish muddati",  # NATIVE-READ
        "van_stock_cases_open": "Ochish",  # NATIVE-READ
        "van_stock_cases_linked_missing": "Bu holat topilmadi",  # NATIVE-READ
        "van_stock_cases_month": "Qaror oyi",  # NATIVE-READ
        "van_stock_cases_charged_total": "Jami undirilgan: {{total}}",  # NATIVE-READ
        "van_stock_cases_empty": "Holatlar yo'q",  # NATIVE-READ
        "van_stock_cases_flagged_self": "Qarorni holatda ko'rsatilgan kishi qildi: belgilangan",  # NATIVE-READ
        "van_stock_cases_superseded_text": "O'zi yopildi: haydovchi sanoqqa rozi bo'lmadi, shuning uchun tovar mashinaga qaytdi va qayta sanoq hal qiladi",  # NATIVE-READ
        "van_stock_decide_title": "Holat №{{id}} · {{kind}}",  # NATIVE-READ
        "van_stock_decide_opened_by": "Kim ochgan",  # NATIVE-READ
        "van_stock_decide_explanation": "Tushuntirish",  # NATIVE-READ
        "van_stock_decide_no_explanation": "Hali yozma tushuntirish yo'q",  # NATIVE-READ
        "van_stock_decide_unit_price": "Aniqlangan kundagi dona narxi",  # NATIVE-READ
        "van_stock_decide_deadline_left": "{{date}} · {{days}} kun qoldi",  # NATIVE-READ
        "van_stock_decide_salary_cap": "Buxgalter buni ish haqidan ushlashda bir oylik maosh chegarasini qo'llaydi.",  # NATIVE-READ
        "van_stock_decide_lawyer": "Aniqlanganiga bir oydan oshdi: buyruq bilan undirishdan oldin yurist bilan maslahatlashing.",  # NATIVE-READ
        "van_stock_decide_decision": "Qaror",  # NATIVE-READ
        "van_stock_decide_pick": "Qarorni tanlang",  # NATIVE-READ
        "van_stock_decide_blocked": "Hozir mumkin emas",  # NATIVE-READ
        "van_stock_effect_warehouse_to_van": "Ombordan mashinaga {{n}} dona o'tkaziladi. Jami son o'zgarmaydi",  # NATIVE-READ
        "van_stock_effect_van_added": "Mashinaga va jami songa {{n}} dona qo'shiladi. Ombordan hech narsa olinmaydi",  # NATIVE-READ
        "van_stock_effect_warehouse_added": "Omborga va jami songa {{n}} dona qo'shiladi",  # NATIVE-READ
        "van_stock_effect_warehouse_taken": "Ombordan va jami sondan {{n}} dona ayiriladi",  # NATIVE-READ
        "van_stock_effect_none": "Qayddagi zaxira o'zgarmaydi",  # NATIVE-READ
        "van_stock_decide_quantity": "To'g'ri son",  # NATIVE-READ
        "van_stock_decide_quantity_required": "To'g'ri sonni kiriting",  # NATIVE-READ
        "van_stock_decide_witness": "Rad etishning guvohi",  # NATIVE-READ
        "van_stock_decide_witness_hint": "Faqat haydovchi yozma tushuntirish bermagan bo'lsa: u bermaganini kim ko'rganini yozing.",  # NATIVE-READ
        "van_stock_decide_note_required": "Izoh yozing: har bir qarorga izoh kerak",  # NATIVE-READ
        "van_stock_decide_save": "Qarorni saqlash",  # NATIVE-READ
        "van_stock_decided": "Qaror saqlandi",  # NATIVE-READ
        "van_stock_decide_charge_amount": "Undirilgan",  # NATIVE-READ
        "van_stock_decide_decided_by": "Qaror qilgan",  # NATIVE-READ
        "van_stock_movements_col_type": "Turi",  # NATIVE-READ
        "van_stock_movements_col_route": "Qayerdan → qayerga",  # NATIVE-READ
        "van_stock_movements_col_drivers": "Haydovchilar",  # NATIVE-READ
        "van_stock_movements_col_actor": "Kim yozgan",  # NATIVE-READ
        "van_stock_movements_col_refs": "Hujjatlar",  # NATIVE-READ
        "van_stock_movements_flagged": "Unga tegishli kishi yozgan: belgilangan",  # NATIVE-READ
        "van_stock_movements_ref_order": "Buyurtma №{{id}}",  # NATIVE-READ
        "van_stock_movements_ref_count": "Sanoq №{{id}}",  # NATIVE-READ
        "van_stock_movements_ref_case": "Holat №{{id}}",  # NATIVE-READ
        "van_stock_movements_ref_transfer": "O'tkazma №{{id}}",  # NATIVE-READ
        "van_stock_movements_ref_load": "Yuklash №{{id}}",  # NATIVE-READ
        "van_stock_movements_empty": "Hali harakatlar yo'q",  # NATIVE-READ
        "van_stock_counts_col_result": "Natija",  # NATIVE-READ
        "van_stock_transfers_col_sent": "Yuborilgan",  # NATIVE-READ
        "van_stock_transfers_col_people": "Kimdan → kimga",  # NATIVE-READ
        "van_stock_transfers_col_waiting": "Kutmoqda / javob berilgan",  # NATIVE-READ
        "van_stock_transfers_status": "O'tkazma holati",  # NATIVE-READ
        "van_stock_transfers_age_hours": "{{n}} soat",  # NATIVE-READ
        "van_stock_transfers_age_days": "{{n}} kun",  # NATIVE-READ
        "van_stock_transfers_line_sent": "{{name}}: yuborildi {{sent}}",  # NATIVE-READ
        "van_stock_transfers_line_counted": "{{name}}: yuborildi {{sent}} · olindi {{counted}}",  # NATIVE-READ
        "van_stock_transfers_alerted": "Slackga xabar berildi",  # NATIVE-READ
        "van_stock_transfers_linked_title": "O'tkazma №{{id}}",  # NATIVE-READ
        "van_stock_transfers_linked_missing": "Bu o'tkazma topilmadi",  # NATIVE-READ
        "van_stock_transfers_empty": "Hali o'tkazmalar yo'q",  # NATIVE-READ
        "van_stock_handovers_col_started": "Reys ochilgan",  # NATIVE-READ
        "van_stock_handovers_col_driver": "Mashinani oldi",  # NATIVE-READ
        "van_stock_handovers_col_previous": "Kimdan keyin",  # NATIVE-READ
        "van_stock_handovers_col_count": "Topshirish sanog'i",  # NATIVE-READ
        "van_stock_handovers_nothing_on_record": "Qaydda hech narsa yo'q: sanoq so'ralmagan",  # NATIVE-READ
        "van_stock_handovers_empty": "Hali topshirishlar yo'q",  # NATIVE-READ
        "van_stock_case_kind_van_short": "Mashina sanog'ida kam",  # NATIVE-READ
        "van_stock_case_kind_van_over": "Mashina sanog'ida ortiq",  # NATIVE-READ
        "van_stock_case_kind_load_disputed": "Yuklash e'tiroz qilingan",  # NATIVE-READ
        "van_stock_case_kind_delivered_unrecorded": "Qaydsiz dona yetkazilgan",  # NATIVE-READ
        "van_stock_case_kind_transfer_short": "O'tkazmada kam",  # NATIVE-READ
        "van_stock_case_kind_transfer_over": "O'tkazmada ortiq",  # NATIVE-READ
        "van_stock_case_kind_warehouse_short": "Ombor sanog'ida kam",  # NATIVE-READ
        "van_stock_case_kind_warehouse_over": "Ombor sanog'ida ortiq",  # NATIVE-READ
        "van_stock_decision_found": "Topildi",  # NATIVE-READ
        "van_stock_decision_counting_error": "Sanoqda xato",  # NATIVE-READ
        "van_stock_decision_charge": "Haydovchidan undirish",  # NATIVE-READ
        "van_stock_decision_write_off": "Sabab bilan hisobdan chiqarish",  # NATIVE-READ
        "van_stock_decision_load_not_recorded": "Yuklash yozilmagan edi",  # NATIVE-READ
        "van_stock_decision_not_company_stock": "Kompaniya tovari emas",  # NATIVE-READ
        "van_stock_decision_recorded_right": "To'g'ri yozilgan",  # NATIVE-READ
        "van_stock_decision_corrected": "N ga tuzatish",  # NATIVE-READ
        "van_stock_decision_back_to_sender": "Yuborgan mashinaga qaytarish",  # NATIVE-READ
        "van_stock_decision_receiver_has_them": "Ular qabul qilgan mashinada",  # NATIVE-READ
        "van_stock_decision_superseded": "O'z-o'zidan yopilgan",  # NATIVE-READ
        "van_stock_case_status_open": "Ochiq",  # NATIVE-READ
        "van_stock_case_status_decided": "Qaror qilingan",  # NATIVE-READ
        "van_stock_case_status_superseded": "O'z-o'zidan yopilgan",  # NATIVE-READ
        "van_stock_movement_receipt": "Qabul",  # NATIVE-READ
        "van_stock_movement_found": "Topildi",  # NATIVE-READ
        "van_stock_movement_load": "Yuklash",  # NATIVE-READ
        "van_stock_movement_return": "Qaytarish",  # NATIVE-READ
        "van_stock_movement_delivery": "Yetkazish",  # NATIVE-READ
        "van_stock_movement_to_case": "Holatga",  # NATIVE-READ
        "van_stock_movement_from_case": "Holatdan",  # NATIVE-READ
        "van_stock_movement_write_off": "Hisobdan chiqarish",  # NATIVE-READ
        "van_stock_movement_correction": "Tuzatish",  # NATIVE-READ
        "van_stock_movement_transfer_send": "O'tkazma yuborildi",  # NATIVE-READ
        "van_stock_movement_transfer_receive": "O'tkazma qabul qilindi",  # NATIVE-READ
        "van_stock_movement_transfer_return": "O'tkazma qaytarildi",  # NATIVE-READ
        "van_stock_place_warehouse": "Ombor",  # NATIVE-READ
        "van_stock_place_vehicle": "Mashina",  # NATIVE-READ
        "van_stock_place_transit": "Yo'lda",  # NATIVE-READ
        "van_stock_place_case": "Holat",  # NATIVE-READ
        "van_stock_place_order": "Buyurtma",  # NATIVE-READ
        "van_stock_place_outside": "Tashqarida",  # NATIVE-READ
        "van_stock_place_written_off": "Hisobdan chiqarilgan",  # NATIVE-READ
        "van_stock_place_unplaced": "Mashinasiz",  # NATIVE-READ
        "van_stock_transfer_status_pending": "Javob kutmoqda",  # NATIVE-READ
        "van_stock_transfer_status_received": "Qabul qilindi",  # NATIVE-READ
        "van_stock_transfer_status_different": "Farq bilan qabul qilindi",  # NATIVE-READ
        "van_stock_transfer_status_rejected": "Rad etildi",  # NATIVE-READ
        "van_stock_transfer_status_cancelled": "Bekor qilindi",  # NATIVE-READ
        "van_stock_mark_delivered_anyway": "Baribir yetkazilgan deb belgilash",  # NATIVE-READ
        "van_stock_mark_delivered_anyway_confirm": "Buyurtma baribir yetkazilgan deb belgilansinmi? Yetishmayotgan donalar topilgan deb qayd etiladi, qayd etilmagan donalar bilan yetkazish bo'yicha holat ochiladi va ofisga xabar beriladi.",  # NATIVE-READ
        "van_stock_mark_delivered_anyway_ok": "Ha, yetkazilgan deb belgilash",  # NATIVE-READ
        "van_stock_shortfall_line": "🚚 Kerak: {{needed}} × {{product}} · bo'sh: {{free}}",  # NATIVE-READ
        "van_stock_not_on_board_no_driver": "Avval haydovchi tayinlang",  # NATIVE-READ
        "van_stock_not_on_board_short": "Mashinada bu buyurtmaga kerakli tovar yetarli emas: {{lines}}",  # NATIVE-READ
        "van_stock_not_on_board_no_trip": "Haydovchi ochiq reysda emas, shuning uchun bu tovarni yetkazadigan mashinasi yo'q",  # NATIVE-READ
        "van_stock_not_on_board_trip_no_vehicle": "Haydovchining reysi mashinasiz ochilgan, shuning uchun bu tovarni yetkazadigan mashinasi yo'q",  # NATIVE-READ
        "van_stock_not_on_board_trip_reopened": "Haydovchi qayta ochilgan eski reysda, shuning uchun bu tovarni yetkazadigan mashinasi yo'q",  # NATIVE-READ
        "van_stock_on_board_line": "{{needed}} ta {{product}} kerak, mashinada {{on_board}} ta",  # NATIVE-READ
        "van_stock_cancel_transfer": "O'tkazmani bekor qilish",  # NATIVE-READ
        "van_stock_cancel_transfer_text": "Tovar {{name}} mashinasiga qaytadi. Ikkala haydovchiga xabar boradi.",  # NATIVE-READ
        "van_stock_transfer_cancelled": "O'tkazma bekor qilindi",  # NATIVE-READ
        "van_stock_office_cancelled_by": "Ofis bekor qildi: {{name}}. {{reason}}",  # NATIVE-READ
        "van_stock_close_answer": "Javobsiz yopish",  # NATIVE-READ
        "van_stock_close_answer_text": "{{name}} bu sanoqqa endi javob bera olmaydi. Holatlar bo'yicha hozir qaror qilish mumkin. Undirish uchun dalil baribir kerak.",  # NATIVE-READ
        "van_stock_answer_closed": "Sanoq javobsiz yopildi",  # NATIVE-READ
        "van_stock_answer_closed_by": "Javobsiz yopilgan: {{name}}. {{reason}}",  # NATIVE-READ
        "van_stock_error_stock_answer_stale": "Bunga allaqachon javob berilgan yoki u yopilgan. Ro'yxat yangilandi.",  # NATIVE-READ
        "van_stock_error_stock_transfer_not_found": "Bu o'tkazma endi mavjud emas",  # NATIVE-READ
        "van_stock_error_stock_count_not_found": "Bu sanoq endi mavjud emas",  # NATIVE-READ
    },
    "ru": {
        "van_stock_error_vehicle_not_found": "Эта машина больше не существует",  # NATIVE-READ
        "van_stock_error_vehicle_name_taken": "У другой машины уже есть такое название",  # NATIVE-READ
        "van_stock_error_vehicle_plate_taken": "У другой машины уже есть такой госномер",  # NATIVE-READ
        "van_stock_vehicle_block_holds_units": "В машине ещё есть товар. Сначала верните его на склад",  # NATIVE-READ
        "van_stock_vehicle_block_open_trip": "У водителя открыт рейс на этой машине. Сначала закройте рейс",  # NATIVE-READ
        "van_stock_vehicle_block_transfer_pending": "Передача на эту машину или с неё ждёт ответа",  # NATIVE-READ
        "van_stock_vehicle_block_open_case": "По этой машине есть открытый случай. Сначала примите решение",  # NATIVE-READ
        "van_stock_error_staff_driver_holds_stock": "У водителя ещё есть складские дела по машине: товар в машине, ожидающий перенос или открытый случай. Сначала закройте их",  # NATIVE-READ
        "van_stock_error_stock_product_not_accessory": "Как запас машин учитываются только аксессуары",  # NATIVE-READ
        "van_stock_block_balance_below_zero": "Там нет столько единиц",  # NATIVE-READ
        "van_stock_error_stock_product_not_found": "Этого товара больше нет",  # NATIVE-READ
        "van_stock_block_idempotency_key_reused": "Это уже записано с другими числами. Обновите страницу",  # NATIVE-READ
        "van_stock_block_self_record": "Вы водите эту машину или едете в ней, поэтому это должен сделать другой сотрудник офиса",  # NATIVE-READ
        "van_stock_block_vehicle_inactive": "Эта машина выведена из работы",  # NATIVE-READ
        "van_stock_block_stop_under_way": "Водитель этой машины едет к клиенту с аксессуаром. Дождитесь доставки",  # NATIVE-READ
        "van_stock_block_transfer_pending": "Передача на эту машину или с неё ждёт ответа",  # NATIVE-READ
        "van_stock_block_recount_pending": "Водитель не согласился с последним подсчётом. Ожидается повторный подсчёт",  # NATIVE-READ
        "van_stock_block_over_case_open": "Прошлый подсчёт нашёл больше, чем по учёту, и по этому случаю ещё нет решения. Примите решение, прежде чем считать снова",  # NATIVE-READ
        "van_stock_block_count_lines_changed": "Список аксессуаров изменился. Обновите страницу и посчитайте заново",  # NATIVE-READ
        "van_stock_block_recount_by_counter": "Этот подсчёт делали вы. Пересчитать должен другой сотрудник офиса",  # NATIVE-READ
        "van_stock_block_not_disputed": "Этот подсчёт не ждёт пересчёта",  # NATIVE-READ
        "van_stock_block_no_driver": "За эту машину не отвечает ни один водитель. Сначала водитель должен открыть на ней рейс",  # NATIVE-READ
        "van_stock_block_open_case": "По этой машине или её водителю есть открытый случай. Сначала примите решение",  # NATIVE-READ
        "van_stock_block_count_required": "Сначала посчитайте машину: загрузка идёт после подсчёта, если с тех пор ничего не менялось",  # NATIVE-READ
        "van_stock_block_handover_after_count": "После подсчёта машину взял другой водитель. Посчитайте её заново",  # NATIVE-READ
        "van_stock_block_warehouse_short": "На складе нет столько единиц",  # NATIVE-READ
        "van_stock_error_stock_case_not_found": "Этого случая больше нет. Обновите страницу",  # NATIVE-READ
        "van_stock_error_stock_case_self_decision": "Этот случай касается вас, поэтому решение должен принять другой менеджер или администратор",  # NATIVE-READ
        "van_stock_error_stock_charge_evidence_required": "Для удержания нужна письменная объяснительная водителя или примечание с именем свидетеля его отказа её дать",  # NATIVE-READ
        "van_stock_error_stock_override_forbidden": "Отметить заказ доставленным без учтённых единиц на машине может только администратор",  # NATIVE-READ
        "van_stock_case_block_not_open": "По этому случаю уже принято решение",  # NATIVE-READ
        "van_stock_case_block_decision_not_allowed": "Такое решение невозможно для этого вида случая",  # NATIVE-READ
        "van_stock_case_block_waiting_for_answer": "Водитель ещё не ответил на подсчёт. Дождитесь его ответа или истечения суток после подсчёта, или закройте подсчёт без ответа",  # NATIVE-READ
        "van_stock_case_block_warehouse_short": "На складе нет столько единиц",  # NATIVE-READ
        "van_stock_case_block_sending_van_short": "В машине, с которой снимается товар, нет столько свободных единиц",  # NATIVE-READ
        "van_stock_case_block_no_driver": "Нет водителя, с которого можно удержать, или водителя, который отвечает за машину и подтвердит исправление",  # NATIVE-READ
        "van_stock_case_block_charge_deadline_passed": "Срок удержания истёк. Недостачу ещё можно списать",  # NATIVE-READ
        "van_stock_case_block_admin_only": "Списать товар со склада может только администратор",  # NATIVE-READ
        "van_stock_case_block_self_decision": "Вы указаны в этом случае или вы его посчитали или записали. Решение должен принять другой менеджер или администратор",  # NATIVE-READ
        # Task 39: the page's own labels (the stock tab, the vans table, the Vans tab, the menu item).
        "van_stock_nav": "Товар в машинах",  # NATIVE-READ
        "van_stock_page_title": "Товар в машинах",  # NATIVE-READ
        "van_stock_tab_stock": "Запас",  # NATIVE-READ
        "van_stock_vans_label": "Машины",  # NATIVE-READ
        "van_stock_load_failed": "Не удалось загрузить товар в машинах",  # NATIVE-READ
        "van_stock_products_title": "Аксессуары",  # NATIVE-READ
        "van_stock_no_accessories": "Аксессуаров пока нет",  # NATIVE-READ
        "van_stock_col_product": "Товар",  # NATIVE-READ
        "van_stock_col_warehouse": "Склад",  # NATIVE-READ
        "van_stock_col_on_vans": "В машинах",  # NATIVE-READ
        "van_stock_col_in_transit": "В пути",  # NATIVE-READ
        "van_stock_col_in_cases": "В случаях",  # NATIVE-READ
        "van_stock_col_on_open_orders": "В открытых заказах",  # NATIVE-READ
        "van_stock_col_available": "Доступно",  # NATIVE-READ
        "van_stock_col_alert_at": "Порог оповещения",  # NATIVE-READ
        "van_stock_over_promised": "Обещано больше, чем есть",  # NATIVE-READ
        "van_stock_warehouse_title": "Склад",  # NATIVE-READ
        "van_stock_col_van": "Машина",  # NATIVE-READ
        "van_stock_col_accountable": "Ответственный водитель",  # NATIVE-READ
        "van_stock_accountable_since": "с {{date}}",  # NATIVE-READ
        "van_stock_no_accountable": "За эту машину никто не отвечает",  # NATIVE-READ
        "van_stock_col_open_trip": "Открытый рейс",  # NATIVE-READ
        "van_stock_open_trip": "Рейс №{{id}}: {{crew}}",  # NATIVE-READ
        "van_stock_no_open_trip": "Нет открытого рейса",  # NATIVE-READ
        "van_stock_col_on_board": "В машине",  # NATIVE-READ
        "van_stock_line": "{{name}}: {{balance}} · свободно {{free}}",  # NATIVE-READ
        "van_stock_nothing_on_board": "В машине ничего нет",  # NATIVE-READ
        "van_stock_col_last_count": "Последний подсчёт",  # NATIVE-READ
        "van_stock_never_counted": "Ещё не считали",  # NATIVE-READ
        "van_stock_count_matched": "Совпал с учётом",  # NATIVE-READ
        "van_stock_count_differed": "Не совпал с учётом",  # NATIVE-READ
        "van_stock_count_agreed": "Водитель согласился",  # NATIVE-READ
        "van_stock_count_disagreed": "Водитель не согласился",  # NATIVE-READ
        "van_stock_count_no_answer": "Водитель не ответил",  # NATIVE-READ
        "van_stock_col_open_cases": "Открытые случаи",  # NATIVE-READ
        "van_stock_col_pending_transfers": "Ожидающие передачи",  # NATIVE-READ
        "van_stock_no_vans": "Нет машин в работе",  # NATIVE-READ
        "van_stock_col_actions": "Действия",  # NATIVE-READ
        "van_stock_vans_add": "Добавить машину",  # NATIVE-READ
        "van_stock_vans_col_name": "Название",  # NATIVE-READ
        "van_stock_vans_col_plate": "Госномер",  # NATIVE-READ
        "van_stock_vans_col_status": "Статус",  # NATIVE-READ
        "van_stock_vans_active": "В работе",  # NATIVE-READ
        "van_stock_vans_inactive": "Выведена из работы",  # NATIVE-READ
        "van_stock_vans_edit": "Изменить",  # NATIVE-READ
        "van_stock_vans_deactivate": "Вывести из работы",  # NATIVE-READ
        "van_stock_vans_deactivate_confirm": "Вывести эту машину из работы?",  # NATIVE-READ
        "van_stock_vans_deactivate_ok": "Да, вывести",  # NATIVE-READ
        "van_stock_vans_cancel": "Отмена",  # NATIVE-READ
        "van_stock_vans_cannot_deactivate": "Эту машину сейчас нельзя вывести из работы",  # NATIVE-READ
        "van_stock_vans_create_title": "Новая машина",  # NATIVE-READ
        "van_stock_vans_edit_title": "Изменить машину",  # NATIVE-READ
        "van_stock_vans_name_required": "Введите название машины",  # NATIVE-READ
        "van_stock_vans_save": "Сохранить",  # NATIVE-READ
        "van_stock_vans_saved": "Машина сохранена",  # NATIVE-READ
        "van_stock_vans_deactivated": "Машина выведена из работы",  # NATIVE-READ
        "van_stock_vans_empty": "Машин пока нет",  # NATIVE-READ
        # Task 40: the stock actions (Count, Load, Take back, Receive, Write off) and the Counts tab. The
        # `van_stock_reason_*` rows are a family: one per reason the overview publishes (`stockReasonText`).
        "van_stock_tab_counts": "Подсчёты",  # NATIVE-READ
        "van_stock_action_load": "Загрузить",  # NATIVE-READ
        "van_stock_action_take_back": "Забрать",  # NATIVE-READ
        "van_stock_action_count": "Посчитать",  # NATIVE-READ
        "van_stock_action_receive": "Принять",  # NATIVE-READ
        "van_stock_action_write_off": "Списать",  # NATIVE-READ
        "van_stock_check_again": "Проверить снова",  # NATIVE-READ
        "van_stock_close": "Закрыть",  # NATIVE-READ
        "van_stock_col_quantity": "Количество",  # NATIVE-READ
        "van_stock_col_reason": "Причина",  # NATIVE-READ
        "van_stock_col_note": "Примечание",  # NATIVE-READ
        "van_stock_count_van_title": "Подсчёт: {{van}}",  # NATIVE-READ
        "van_stock_count_warehouse_title": "Подсчёт склада",  # NATIVE-READ
        "van_stock_count_hint": "Посчитайте, что есть, и введите каждое число, 0 если нет. Учёт покажется только после сохранения.",  # NATIVE-READ
        "van_stock_count_cannot": "Этот подсчёт сейчас сделать нельзя",  # NATIVE-READ
        "van_stock_count_required": "Введите посчитанное число, 0 если нет",  # NATIVE-READ
        "van_stock_count_save": "Сохранить подсчёт",  # NATIVE-READ
        "van_stock_count_save_and_continue": "Сохранить и продолжить",  # NATIVE-READ
        "van_stock_load_count_title": "Загрузка: {{van}} · шаг 1 из 2: подсчёт",  # NATIVE-READ
        "van_stock_load_count_hint": "Сначала посчитайте то, что уже есть в машине, пока ничего в неё не положили. Если ничего нет, введите 0. Сколько загружаете, введёте на следующем шаге.",  # NATIVE-READ
        "van_stock_count_col_counted": "Посчитано",  # NATIVE-READ
        "van_stock_count_col_expected": "По учёту",  # NATIVE-READ
        "van_stock_count_col_difference": "Разница",  # NATIVE-READ
        "van_stock_count_cases_opened": "Открыто случаев: {{n}}",  # NATIVE-READ
        "van_stock_count_no_cases": "Случаев не открыто",  # NATIVE-READ
        "van_stock_count_kind_office": "Подсчёт офиса",  # NATIVE-READ
        "van_stock_count_kind_handover": "Подсчёт при передаче",  # NATIVE-READ
        "van_stock_count_kind_recount": "Пересчёт",  # NATIVE-READ
        "van_stock_load_title": "Загрузка: {{van}}",  # NATIVE-READ
        "van_stock_load_hint": "Введите, сколько каждого товара грузится в машину. Водителя попросят подтвердить загрузку.",  # NATIVE-READ
        "van_stock_load_cannot": "Эту машину сейчас нельзя загрузить",  # NATIVE-READ
        "van_stock_load_count_differed": "Подсчёт не совпал с учётом",  # NATIVE-READ
        "van_stock_load_col_on_van": "В машине после подсчёта",  # NATIVE-READ
        "van_stock_load_col_todays_need": "Нужно на сегодняшние заказы",  # NATIVE-READ
        "van_stock_loaded": "Загружено. Водителя попросили подтвердить",  # NATIVE-READ
        "van_stock_take_back_title": "Забрать из машины {{van}}",  # NATIVE-READ
        "van_stock_take_back_hint": "Введите, что вы забрали из машины. Это сразу вернётся на склад; водителя попросят подтвердить.",  # NATIVE-READ
        "van_stock_taken_back": "Возвращено на склад",  # NATIVE-READ
        "van_stock_receive_title": "Приём на склад",  # NATIVE-READ
        "van_stock_received": "Принято на склад",  # NATIVE-READ
        "van_stock_write_off_title": "Списание со склада",  # NATIVE-READ
        "van_stock_write_off_hint": "Списывается по сегодняшней цене каталога.",  # NATIVE-READ
        "van_stock_written_off": "Списано",  # NATIVE-READ
        "van_stock_pick_product": "Выберите товар",  # NATIVE-READ
        "van_stock_pick_reason": "Выберите причину",  # NATIVE-READ
        "van_stock_quantity_required": "Введите количество, не меньше 1",  # NATIVE-READ
        "van_stock_reason_supplier": "От поставщика",  # NATIVE-READ
        "van_stock_reason_already_in_stock": "Уже было на полке",  # NATIVE-READ
        "van_stock_reason_damaged": "Повреждён",  # NATIVE-READ
        "van_stock_reason_lost": "Потерян",  # NATIVE-READ
        "van_stock_reason_theft_reported": "Заявлено о краже",  # NATIVE-READ
        "van_stock_reason_entry_error": "Ошибка ввода",  # NATIVE-READ
        "van_stock_counts_col_when": "Когда",  # NATIVE-READ
        "van_stock_counts_col_place": "Место",  # NATIVE-READ
        "van_stock_counts_col_kind": "Вид",  # NATIVE-READ
        "van_stock_counts_col_counter": "Кто считал",  # NATIVE-READ
        "van_stock_counts_col_answer": "Ответ водителя",  # NATIVE-READ
        "van_stock_counts_col_cases": "Случаи",  # NATIVE-READ
        "van_stock_counts_empty": "Подсчётов пока нет",  # NATIVE-READ
        "van_stock_counts_facts": "{{kind}} · {{date}} · считал {{name}}",  # NATIVE-READ
        "van_stock_counts_linked_title": "Подсчёт №{{id}}",  # NATIVE-READ
        "van_stock_counts_linked_missing": "Этот подсчёт не найден",  # NATIVE-READ
        "van_stock_tab_handovers": "Смены водителя",  # NATIVE-READ
        "van_stock_tab_movements": "Движения",  # NATIVE-READ
        "van_stock_tab_cases": "Случаи",  # NATIVE-READ
        "van_stock_tab_transfers": "Передачи товара",  # NATIVE-READ
        "van_stock_reason_charged": "Удержано с водителя",  # NATIVE-READ
        "van_stock_reason_delivered_unrecorded": "Доставлено без единицы в учёте",  # NATIVE-READ
        "van_stock_counts_flagged_own_recount": "Администратор пересчитал свой же подсчёт: отмечено",  # NATIVE-READ
        "van_stock_cases_col_driver": "Водитель",  # NATIVE-READ
        "van_stock_cases_col_discovered": "Обнаружено",  # NATIVE-READ
        "van_stock_cases_col_value": "Стоимость",  # NATIVE-READ
        "van_stock_cases_col_deadline": "Срок удержания",  # NATIVE-READ
        "van_stock_cases_open": "Открыть",  # NATIVE-READ
        "van_stock_cases_linked_missing": "Этот случай не найден",  # NATIVE-READ
        "van_stock_cases_month": "Месяц решения",  # NATIVE-READ
        "van_stock_cases_charged_total": "Всего удержано: {{total}}",  # NATIVE-READ
        "van_stock_cases_empty": "Случаев нет",  # NATIVE-READ
        "van_stock_cases_flagged_self": "Решение принял тот, кто указан в случае: отмечено",  # NATIVE-READ
        "van_stock_cases_superseded_text": "Закрыт сам: водитель не согласился с подсчётом, поэтому товар вернулся в машину, а решит пересчёт",  # NATIVE-READ
        "van_stock_decide_title": "Случай №{{id}} · {{kind}}",  # NATIVE-READ
        "van_stock_decide_opened_by": "Кто открыл",  # NATIVE-READ
        "van_stock_decide_explanation": "Объяснение",  # NATIVE-READ
        "van_stock_decide_no_explanation": "Письменного объяснения пока нет",  # NATIVE-READ
        "van_stock_decide_unit_price": "Цена за единицу на день обнаружения",  # NATIVE-READ
        "van_stock_decide_deadline_left": "{{date}} · осталось дней: {{days}}",  # NATIVE-READ
        "van_stock_decide_salary_cap": "Бухгалтер применяет предел в один месячный оклад, удерживая это из зарплаты.",  # NATIVE-READ
        "van_stock_decide_lawyer": "С обнаружения прошло больше месяца: перед взысканием по приказу посоветуйтесь с юристом.",  # NATIVE-READ
        "van_stock_decide_decision": "Решение",  # NATIVE-READ
        "van_stock_decide_pick": "Выберите решение",  # NATIVE-READ
        "van_stock_decide_blocked": "Сейчас невозможно",  # NATIVE-READ
        "van_stock_effect_warehouse_to_van": "Переносит {{n}} со склада в машину. Общее количество не меняется",  # NATIVE-READ
        "van_stock_effect_van_added": "Добавляет {{n}} в машину и в общее количество. Со склада ничего не списывается",  # NATIVE-READ
        "van_stock_effect_warehouse_added": "Добавляет {{n}} на склад и в общее количество",  # NATIVE-READ
        "van_stock_effect_warehouse_taken": "Убирает {{n}} со склада и из общего количества",  # NATIVE-READ
        "van_stock_effect_none": "Остаток по учёту не меняется",  # NATIVE-READ
        "van_stock_decide_quantity": "Правильное количество",  # NATIVE-READ
        "van_stock_decide_quantity_required": "Введите правильное количество",  # NATIVE-READ
        "van_stock_decide_witness": "Свидетель отказа",  # NATIVE-READ
        "van_stock_decide_witness_hint": "Только если водитель не дал письменного объяснения: укажите, кто видел, что он отказался его дать.",  # NATIVE-READ
        "van_stock_decide_note_required": "Напишите примечание: оно нужно для каждого решения",  # NATIVE-READ
        "van_stock_decide_save": "Сохранить решение",  # NATIVE-READ
        "van_stock_decided": "Решение сохранено",  # NATIVE-READ
        "van_stock_decide_charge_amount": "Удержано",  # NATIVE-READ
        "van_stock_decide_decided_by": "Кто решил",  # NATIVE-READ
        "van_stock_movements_col_type": "Тип",  # NATIVE-READ
        "van_stock_movements_col_route": "Откуда → куда",  # NATIVE-READ
        "van_stock_movements_col_drivers": "Водители",  # NATIVE-READ
        "van_stock_movements_col_actor": "Кто записал",  # NATIVE-READ
        "van_stock_movements_col_refs": "Записи",  # NATIVE-READ
        "van_stock_movements_flagged": "Записал тот, кого это касается: отмечено",  # NATIVE-READ
        "van_stock_movements_ref_order": "Заказ №{{id}}",  # NATIVE-READ
        "van_stock_movements_ref_count": "Подсчёт №{{id}}",  # NATIVE-READ
        "van_stock_movements_ref_case": "Случай №{{id}}",  # NATIVE-READ
        "van_stock_movements_ref_transfer": "Передача №{{id}}",  # NATIVE-READ
        "van_stock_movements_ref_load": "Загрузка №{{id}}",  # NATIVE-READ
        "van_stock_movements_empty": "Движений пока нет",  # NATIVE-READ
        "van_stock_counts_col_result": "Результат",  # NATIVE-READ
        "van_stock_transfers_col_sent": "Отправлено",  # NATIVE-READ
        "van_stock_transfers_col_people": "От кого → кому",  # NATIVE-READ
        "van_stock_transfers_col_waiting": "Ждёт / отвечено",  # NATIVE-READ
        "van_stock_transfers_status": "Статус передачи",  # NATIVE-READ
        "van_stock_transfers_age_hours": "{{n}} ч",  # NATIVE-READ
        "van_stock_transfers_age_days": "{{n}} дн.",  # NATIVE-READ
        "van_stock_transfers_line_sent": "{{name}}: отправлено {{sent}}",  # NATIVE-READ
        "van_stock_transfers_line_counted": "{{name}}: отправлено {{sent}} · получено {{counted}}",  # NATIVE-READ
        "van_stock_transfers_alerted": "Сообщено в Slack",  # NATIVE-READ
        "van_stock_transfers_linked_title": "Передача №{{id}}",  # NATIVE-READ
        "van_stock_transfers_linked_missing": "Эта передача не найдена",  # NATIVE-READ
        "van_stock_transfers_empty": "Передач пока нет",  # NATIVE-READ
        "van_stock_handovers_col_started": "Рейс открыт",  # NATIVE-READ
        "van_stock_handovers_col_driver": "Принял машину",  # NATIVE-READ
        "van_stock_handovers_col_previous": "После кого",  # NATIVE-READ
        "van_stock_handovers_col_count": "Подсчёт при передаче",  # NATIVE-READ
        "van_stock_handovers_nothing_on_record": "По учёту ничего: подсчёт не запрашивался",  # NATIVE-READ
        "van_stock_handovers_empty": "Смен водителя пока нет",  # NATIVE-READ
        "van_stock_case_kind_van_short": "Недостача в машине",  # NATIVE-READ
        "van_stock_case_kind_van_over": "Излишек в машине",  # NATIVE-READ
        "van_stock_case_kind_load_disputed": "Загрузка оспорена",  # NATIVE-READ
        "van_stock_case_kind_delivered_unrecorded": "Доставлено без единицы в учёте",  # NATIVE-READ
        "van_stock_case_kind_transfer_short": "Недостача при передаче",  # NATIVE-READ
        "van_stock_case_kind_transfer_over": "Излишек при передаче",  # NATIVE-READ
        "van_stock_case_kind_warehouse_short": "Недостача на складе",  # NATIVE-READ
        "van_stock_case_kind_warehouse_over": "Излишек на складе",  # NATIVE-READ
        "van_stock_decision_found": "Найдено",  # NATIVE-READ
        "van_stock_decision_counting_error": "Ошибка подсчёта",  # NATIVE-READ
        "van_stock_decision_charge": "Удержать с водителя",  # NATIVE-READ
        "van_stock_decision_write_off": "Списать с причиной",  # NATIVE-READ
        "van_stock_decision_load_not_recorded": "Загрузка не была записана",  # NATIVE-READ
        "van_stock_decision_not_company_stock": "Не товар компании",  # NATIVE-READ
        "van_stock_decision_recorded_right": "Записано верно",  # NATIVE-READ
        "van_stock_decision_corrected": "Исправить на N",  # NATIVE-READ
        "van_stock_decision_back_to_sender": "Вернуть в машину-отправитель",  # NATIVE-READ
        "van_stock_decision_receiver_has_them": "Они в машине-получателе",  # NATIVE-READ
        "van_stock_decision_superseded": "Закрыт сам",  # NATIVE-READ
        "van_stock_case_status_open": "Открыт",  # NATIVE-READ
        "van_stock_case_status_decided": "Решён",  # NATIVE-READ
        "van_stock_case_status_superseded": "Закрыт сам",  # NATIVE-READ
        "van_stock_movement_receipt": "Приём",  # NATIVE-READ
        "van_stock_movement_found": "Найдено",  # NATIVE-READ
        "van_stock_movement_load": "Загрузка",  # NATIVE-READ
        "van_stock_movement_return": "Возврат",  # NATIVE-READ
        "van_stock_movement_delivery": "Доставка",  # NATIVE-READ
        "van_stock_movement_to_case": "В случай",  # NATIVE-READ
        "van_stock_movement_from_case": "Из случая",  # NATIVE-READ
        "van_stock_movement_write_off": "Списание",  # NATIVE-READ
        "van_stock_movement_correction": "Исправление",  # NATIVE-READ
        "van_stock_movement_transfer_send": "Передача отправлена",  # NATIVE-READ
        "van_stock_movement_transfer_receive": "Передача получена",  # NATIVE-READ
        "van_stock_movement_transfer_return": "Передача возвращена",  # NATIVE-READ
        "van_stock_place_warehouse": "Склад",  # NATIVE-READ
        "van_stock_place_vehicle": "Машина",  # NATIVE-READ
        "van_stock_place_transit": "В пути",  # NATIVE-READ
        "van_stock_place_case": "Случай",  # NATIVE-READ
        "van_stock_place_order": "Заказ",  # NATIVE-READ
        "van_stock_place_outside": "Вне учёта",  # NATIVE-READ
        "van_stock_place_written_off": "Списано",  # NATIVE-READ
        "van_stock_place_unplaced": "Без машины",  # NATIVE-READ
        "van_stock_transfer_status_pending": "Ждёт ответа",  # NATIVE-READ
        "van_stock_transfer_status_received": "Получено",  # NATIVE-READ
        "van_stock_transfer_status_different": "Получено с расхождением",  # NATIVE-READ
        "van_stock_transfer_status_rejected": "Отклонено",  # NATIVE-READ
        "van_stock_transfer_status_cancelled": "Отменено",  # NATIVE-READ
        "van_stock_mark_delivered_anyway": "Всё равно отметить доставленным",  # NATIVE-READ
        "van_stock_mark_delivered_anyway_confirm": "Всё равно отметить заказ доставленным? Недостающие единицы будут записаны как найденные, будет открыт случай о доставке без учтённых единиц, а офис получит уведомление.",  # NATIVE-READ
        "van_stock_mark_delivered_anyway_ok": "Да, отметить доставленным",  # NATIVE-READ
        "van_stock_shortfall_line": "🚚 Нужно: {{needed}} × {{product}} · свободно: {{free}}",  # NATIVE-READ
        "van_stock_not_on_board_no_driver": "Сначала назначьте водителя",  # NATIVE-READ
        "van_stock_not_on_board_short": "В машине не хватает единиц для этого заказа: {{lines}}",  # NATIVE-READ
        "van_stock_not_on_board_no_trip": "Водитель не в открытом рейсе, поэтому у него нет машины, с которой доставить этот товар",  # NATIVE-READ
        "van_stock_not_on_board_trip_no_vehicle": "Рейс водителя открыт без машины, поэтому у него нет машины, с которой доставить этот товар",  # NATIVE-READ
        "van_stock_not_on_board_trip_reopened": "Водитель в старом рейсе, который открыли заново, поэтому у него нет машины, с которой доставить этот товар",  # NATIVE-READ
        "van_stock_on_board_line": "{{product}}: нужно {{needed}} шт., в машине {{on_board}} шт.",  # NATIVE-READ
        "van_stock_cancel_transfer": "Отменить передачу",  # NATIVE-READ
        "van_stock_cancel_transfer_text": "Товар вернётся в машину водителя {{name}}. Оба водителя получат сообщение.",  # NATIVE-READ
        "van_stock_transfer_cancelled": "Передача отменена",  # NATIVE-READ
        "van_stock_office_cancelled_by": "Отменил офис: {{name}}. {{reason}}",  # NATIVE-READ
        "van_stock_close_answer": "Закрыть без ответа",  # NATIVE-READ
        "van_stock_close_answer_text": "{{name}} больше не сможет ответить на этот пересчёт. Решения по случаям можно принять сейчас. Для удержания по-прежнему нужны доказательства.",  # NATIVE-READ
        "van_stock_answer_closed": "Пересчёт закрыт без ответа",  # NATIVE-READ
        "van_stock_answer_closed_by": "Закрыто без ответа: {{name}}. {{reason}}",  # NATIVE-READ
        "van_stock_error_stock_answer_stale": "На это уже ответили, или оно закрыто. Список обновлён.",  # NATIVE-READ
        "van_stock_error_stock_transfer_not_found": "Этой передачи больше нет",  # NATIVE-READ
        "van_stock_error_stock_count_not_found": "Этого пересчёта больше нет",  # NATIVE-READ
    },
}


def seed_ui_van_stock_translations(user_id: int | None = None) -> None:
    """Upsert the van-stock admin-UI translations (idempotent)."""
    AdminUiTranslationService.seed_namespace(UI_STAFF_NAMESPACE, VAN_STOCK_TRANSLATIONS, user_id=user_id)


def main() -> None:
    app = create_app()
    with app.app_context():
        seed_ui_van_stock_translations()
        total = sum(len(v) for v in VAN_STOCK_TRANSLATIONS.values())
        print(f"Seeded {total} van-stock ui_staff translation rows.")


if __name__ == "__main__":
    main()
