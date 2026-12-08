import frappe
from frappe.utils import flt


def update_project_task_costing(doc, method=None):
	"""Recalculate per-task costing rows on the Project document."""
	if isinstance(doc, str):
		project = frappe.get_doc("Project", doc)
	else:
		project = doc

	if not project.name or project.is_new():
		return

	tasks = frappe.get_all(
		"Task",
		filters={"project": project.name},
		fields=["name", "subject", "expected_time", "task_weight"],
		order_by="creation asc",
	)

	# Helper to sum a field grouped by a task column on submitted docs
	def get_grouped_sum(doctype, task_field, amount_field, extra_filters=None):
		if not frappe.db.has_column(doctype, task_field):
			return {}

		filters = {"project": project.name, "docstatus": 1, task_field: ["is", "set"]}
		if extra_filters:
			filters.update(extra_filters)

		rows = frappe.get_all(
			doctype,
			filters=filters,
			fields=[f"{task_field} as task", f"sum({amount_field}) as total"],
			group_by=task_field,
		)
		return {r.task: flt(r.total) for r in rows if r.task}

	# 1. Timesheet Costs & Billable Amounts (native `task` field on Timesheet Detail)
	ts_rows = frappe.db.sql(
		"""
		SELECT
			tsd.task,
			SUM(tsd.costing_amount) AS costing_amount,
			SUM(tsd.billing_amount) AS billable_amount
		FROM `tabTimesheet Detail` tsd
		INNER JOIN `tabTimesheet` ts ON ts.name = tsd.parent
		WHERE ts.docstatus = 1
			AND tsd.project = %s
			AND IFNULL(tsd.task, '') != ''
		GROUP BY tsd.task
		""",
		(project.name,),
		as_dict=True,
	)
	ts_map = {r.task: r for r in ts_rows}

	# 2. Purchase Cost (Purchase Invoice Item with `custom_task`)
	purchase_map = get_grouped_sum("Purchase Invoice Item", "custom_task", "base_net_amount")

	# 3. Consumed Material Cost (Stock Entry Detail with `custom_task` on Material Issue/Manufacture)
	material_rows = frappe.db.sql(
		"""
		SELECT
			sed.custom_task AS task,
			SUM(sed.basic_amount) AS total
		FROM `tabStock Entry Detail` sed
		INNER JOIN `tabStock Entry` se ON se.name = sed.parent
		WHERE se.docstatus = 1
			AND se.purpose IN ('Material Issue', 'Material Consumption for Manufacture')
			AND sed.project = %s
			AND IFNULL(sed.custom_task, '') != ''
		GROUP BY sed.custom_task
		""",
		(project.name,),
		as_dict=True,
	) if frappe.db.has_column("Stock Entry Detail", "custom_task") else []
	material_map = {r.task: flt(r.total) for r in material_rows}

	# 4. Expense Claims (Expense Claim Detail if HRMS is installed and has `custom_task` or `task`)
	expense_map = {}
	if frappe.db.exists("DocType", "Expense Claim Detail"):
		ec_task_field = "task" if frappe.db.has_column("Expense Claim Detail", "task") else "custom_task"
		expense_map = get_grouped_sum("Expense Claim Detail", ec_task_field, "sanctioned_amount")

	# 5. Billed Amount (Sales Invoice Item with `custom_task`)
	billed_map = get_grouped_sum("Sales Invoice Item", "custom_task", "base_net_amount")

	# 6. Sales Order Amount (Sales Order Item with `custom_task`)
	sales_map = get_grouped_sum("Sales Order Item", "custom_task", "base_net_amount")

	# Rebuild child table rows
	project.set("custom_task_costing", [])

	for t in tasks:
		task_id = t.name
		costing_amt = flt(ts_map.get(task_id, {}).get("costing_amount"))
		billable_amt = flt(ts_map.get(task_id, {}).get("billable_amount"))
		purchase_cost = flt(purchase_map.get(task_id))
		material_cost = flt(material_map.get(task_id))
		expense_cost = flt(expense_map.get(task_id))
		billed_amt = flt(billed_map.get(task_id))
		sales_amt = flt(sales_map.get(task_id))

		total_cost = costing_amt + purchase_cost + material_cost + expense_cost
		gross_margin = billed_amt - total_cost

		project.append(
			"custom_task_costing",
			{
				"task": task_id,
				"task_subject": t.subject,
				"total_costing_amount": costing_amt,
				"total_purchase_cost": purchase_cost,
				"total_consumed_material_cost": material_cost,
				"total_expense_claim": expense_cost,
				"total_billable_amount": billable_amt,
				"total_billed_amount": billed_amt,
				"total_sales_amount": sales_amt,
				"gross_margin": gross_margin,
			},
		)

	# If triggered from an external transaction (e.g., Timesheet/Invoice submit), persist directly
	if method == "on_transaction_change":
		project.flags.ignore_validate_update_after_submit = True
		project.save(ignore_permissions=True)


def sync_project_from_transaction(doc, method=None):
	"""Trigger Project task costing recalculation when linked transactions submit/cancel."""
	projects = set()

	if doc.get("project"):
		projects.add(doc.project)

	for child_field in ("items", "time_logs", "expenses"):
		for row in doc.get(child_field) or []:
			if row.get("project"):
				projects.add(row.project)

	for proj in projects:
		update_project_task_costing(proj, method="on_transaction_change")
