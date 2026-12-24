frappe.ui.form.on("Purchase Invoice", {
    setup(frm) {
        // 1. Filter custom_task if it is on the Purchase Invoice header
        if (frm.fields_dict.custom_task) {
            frm.set_query("custom_task", function(doc) {
                if (doc.project) {
                    return {
                        filters: {
                            project: doc.project
                        }
                    };
                }
            });
        }

    },

    // Auto-populate header project when header custom_task is selected first
    custom_task(frm) {
        if (frm.doc.custom_task && !frm.doc.project) {
            frappe.db.get_value("Task", frm.doc.custom_task, "project").then(r => {
                if (r.message && r.message.project) {
                    frm.set_value("project", r.message.project);
                }
            });
        }
    }
});
