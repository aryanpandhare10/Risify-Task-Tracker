import datetime as dt

import streamlit as st

from auth import require_login
from db import (
    list_projects,
    create_project,
    get_project,
    list_profiles,
    add_project_member,
    list_project_members,
    list_tasks,
    list_subtasks,
    create_task,
    update_task,
    delete_task,
    list_comments,
    create_comment,
)
import utils
import db

if not hasattr(db, "clear_cache"):  # Streamlit Cloud can keep an old db module after a deploy
    import importlib
    importlib.reload(db)

profile = require_login()

st.title("📁 Projects")

# ---------------------------------------------------------------
# Create project
# ---------------------------------------------------------------
with st.expander("➕ Create new project"):
    with st.form("new_project"):
        key = st.text_input("Project key (short code, e.g. ENG)", max_chars=10)
        name = st.text_input("Project name")
        description = st.text_area("Description")
        submitted = st.form_submit_button("Create project")
    if submitted:
        if not key or not name:
            st.error("Key and name are required.")
        else:
            proj = create_project(key, name, description, profile["id"], profile["id"])
            add_project_member(proj["id"], profile["id"], "lead")
            st.success(f"Created project {proj['key']}")
            st.rerun()

projects = list_projects()
if not projects:
    st.info("No projects yet — create one above.")
    st.stop()

project_labels = {f"{p['key']} — {p['name']}": p["id"] for p in projects}
selected_label = st.selectbox("Select a project", list(project_labels.keys()))
project_id = project_labels[selected_label]
project = get_project(project_id)

st.subheader(f"{project['key']} — {project['name']}")
st.write(project.get("description") or "_No description_")

all_profiles = list_profiles()
profile_map = utils.name_to_id_map(all_profiles)
id_to_name = {v: k for k, v in profile_map.items()}

tab_tasks, tab_members = st.tabs(["Tasks", "Members"])

# ---------------------------------------------------------------
# Tasks tab
# ---------------------------------------------------------------
with tab_tasks:
    with st.expander("➕ Add a task"):
        with st.form("new_task"):
            title = st.text_input("Title")
            desc = st.text_area("Description")
            c1, c2, c3 = st.columns(3)
            issue_type = c1.selectbox("Type", utils.ISSUE_TYPE_ROOT_OPTIONS)
            priority = c2.selectbox("Priority", utils.PRIORITY_OPTIONS, index=2)
            assignee_name = c3.selectbox("Assigned To", ["Unassigned"] + list(profile_map.keys()))
            c4, c5 = st.columns(2)
            due = c4.date_input("Due date", value=None)
            estimate_hours = c5.number_input("Estimated hours", min_value=0.0, step=0.5, value=0.0)
            submitted_task = st.form_submit_button("Create task")
        if submitted_task:
            if not title:
                st.error("Title is required.")
            else:
                assignee_id = profile_map.get(assignee_name)
                create_task(
                    project_id, title, desc, issue_type, priority, assignee_id,
                    profile["id"], due_date=str(due) if due else None,
                    estimate_hours=estimate_hours,
                )
                st.success("Task created.")
                st.rerun()

    # One query for the project's tasks + sub-tasks and one for all their
    # comments, instead of two queries per task.
    _project_tasks = list_tasks(project_id=project_id)
    root_tasks = [x for x in _project_tasks if not x.get("parent_id")]
    _subs_by_parent: dict = {}
    for _x in sorted(_project_tasks, key=lambda x: x.get("created_at") or ""):
        if _x.get("parent_id"):
            _subs_by_parent.setdefault(_x["parent_id"], []).append(_x)
    _comments_by_task: dict = {}
    for _c in db.list_comments_for_tasks([x["id"] for x in root_tasks]):
        _comments_by_task.setdefault(_c["task_id"], []).append(_c)
    st.write(f"**{len(root_tasks)} task(s)**")

    for t in root_tasks:
        with st.container(border=True):
            top = st.columns([5, 2, 2, 2])
            top[0].markdown(
                f"**{t['task_key']}** {utils.ISSUE_TYPE_ICONS.get(t['issue_type'], '')} {t['title']}"
            )
            top[1].write(utils.STATUS_LABELS.get(t["status"], t["status"]))
            top[2].write(f"{utils.PRIORITY_ICONS.get(t['priority'], '')} {t['priority']}")
            assignee = t.get("profiles") or {}
            top[3].write(assignee.get("full_name") or "Unassigned")

            with st.expander("Details, sub-tasks & comments"):
                st.markdown("##### Edit task")
                edit_title = st.text_input("Title", value=t["title"], key=f"edit_title_{t['id']}")
                edit_desc = st.text_area(
                    "Description", value=t.get("description") or "", key=f"edit_desc_{t['id']}"
                )
                ecol1, ecol2 = st.columns(2)
                edit_priority = ecol1.selectbox(
                    "Priority", utils.PRIORITY_OPTIONS,
                    index=utils.PRIORITY_OPTIONS.index(t["priority"]),
                    key=f"edit_priority_{t['id']}",
                )
                current_due = dt.date.fromisoformat(t["due_date"]) if t.get("due_date") else None
                edit_due = ecol2.date_input("Due date", value=current_due, key=f"edit_due_{t['id']}")
                if st.button("💾 Save edits", key=f"save_edit_{t['id']}"):
                    if not edit_title:
                        st.error("Title is required.")
                    else:
                        update_task(
                            t["id"], profile["id"],
                            title=edit_title, description=edit_desc, priority=edit_priority,
                            due_date=str(edit_due) if edit_due else None,
                        )
                        st.rerun()

                del_col1, del_col2 = st.columns([3, 1])
                confirm_delete = del_col1.checkbox(
                    "Confirm delete this task (and its sub-tasks)", key=f"confirm_del_{t['id']}"
                )
                if del_col2.button("🗑️ Delete task", key=f"del_{t['id']}", disabled=not confirm_delete):
                    delete_task(t["id"])
                    st.success("Task deleted.")
                    st.rerun()

                st.divider()

                cols = st.columns([2, 2, 1, 1, 1])
                new_status = cols[0].selectbox(
                    "Status", utils.STATUS_OPTIONS,
                    index=utils.STATUS_OPTIONS.index(t["status"]),
                    key=f"status_{t['id']}",
                )
                assignee_options = ["Unassigned"] + list(profile_map.keys())
                current_assignee_name = assignee.get("full_name") or "Unassigned"
                new_assignee_name = cols[1].selectbox(
                    "Assignee", assignee_options,
                    index=assignee_options.index(current_assignee_name)
                    if current_assignee_name in assignee_options else 0,
                    key=f"assignee_{t['id']}",
                )
                new_estimate = cols[2].number_input(
                    "Est. hours", min_value=0.0, step=0.5,
                    value=float(t.get("estimate_hours") or 0),
                    key=f"estimate_{t['id']}",
                )
                new_logged = cols[3].number_input(
                    "Logged hours", min_value=0.0, step=0.5,
                    value=float(t.get("logged_hours") or 0),
                    key=f"logged_{t['id']}",
                )
                cols[4].write("")
                if cols[4].button("Save", key=f"save_{t['id']}"):
                    update_task(
                        t["id"], profile["id"],
                        status=new_status,
                        assignee_id=profile_map.get(new_assignee_name),
                        estimate_hours=new_estimate,
                        logged_hours=new_logged,
                    )
                    st.rerun()

                st.markdown("##### Sub-tasks")
                subtasks = _subs_by_parent.get(t["id"], [])
                if not subtasks:
                    st.caption("No sub-tasks yet.")
                for st_ in subtasks:
                    sub_assignee = st_.get("profiles") or {}
                    sub_row = st.columns([4, 1])
                    sub_row[0].write(
                        f"- **{st_['task_key']}** {st_['title']} — "
                        f"{utils.STATUS_LABELS.get(st_['status'])} "
                        f"({sub_assignee.get('full_name') or 'Unassigned'}, "
                        f"{st_.get('estimate_hours') or 0}h)"
                    )
                    with sub_row[1].popover("✏️ Edit"):
                        sub_edit_title = st.text_input(
                            "Title", value=st_["title"], key=f"sub_edit_title_{st_['id']}"
                        )
                        sub_edit_status = st.selectbox(
                            "Status", utils.STATUS_OPTIONS,
                            index=utils.STATUS_OPTIONS.index(st_["status"]),
                            key=f"sub_edit_status_{st_['id']}",
                        )
                        sub_assignee_options = ["Unassigned"] + list(profile_map.keys())
                        sub_current_assignee_name = sub_assignee.get("full_name") or "Unassigned"
                        sub_edit_assignee_name = st.selectbox(
                            "Assignee", sub_assignee_options,
                            index=sub_assignee_options.index(sub_current_assignee_name)
                            if sub_current_assignee_name in sub_assignee_options else 0,
                            key=f"sub_edit_assignee_{st_['id']}",
                        )
                        sub_edit_estimate = st.number_input(
                            "Estimated hours", min_value=0.0, step=0.5,
                            value=float(st_.get("estimate_hours") or 0),
                            key=f"sub_edit_est_{st_['id']}",
                        )
                        if st.button("💾 Save", key=f"sub_save_{st_['id']}"):
                            update_task(
                                st_["id"], profile["id"],
                                title=sub_edit_title, status=sub_edit_status,
                                assignee_id=profile_map.get(sub_edit_assignee_name),
                                estimate_hours=sub_edit_estimate,
                            )
                            st.rerun()

                        st.divider()
                        sub_confirm_delete = st.checkbox(
                            "Confirm delete this sub-task", key=f"sub_confirm_del_{st_['id']}"
                        )
                        if st.button(
                            "🗑️ Delete sub-task", key=f"sub_del_{st_['id']}",
                            disabled=not sub_confirm_delete,
                        ):
                            delete_task(st_["id"])
                            st.rerun()

                with st.form(f"subtask_form_{t['id']}"):
                    sub_title = st.text_input("New sub-task title", key=f"sub_title_{t['id']}")
                    sub_c1, sub_c2 = st.columns(2)
                    sub_assignee_name = sub_c1.selectbox(
                        "Assignee", ["Unassigned"] + list(profile_map.keys()),
                        key=f"sub_assignee_{t['id']}",
                    )
                    sub_estimate = sub_c2.number_input(
                        "Estimated hours", min_value=0.0, step=0.5, value=0.0,
                        key=f"sub_estimate_{t['id']}",
                    )
                    sub_submitted = st.form_submit_button("Add sub-task")
                if sub_submitted and sub_title:
                    create_task(
                        project_id, sub_title, "", "subtask", "medium",
                        profile_map.get(sub_assignee_name), profile["id"], parent_id=t["id"],
                        estimate_hours=sub_estimate,
                    )
                    st.rerun()

                st.markdown("##### Comments")
                for c in _comments_by_task.get(t["id"], []):
                    author = (c.get("profiles") or {}).get("full_name", "Someone")
                    st.markdown(f"**{author}:** {c['body']}")
                with st.form(f"comment_form_{t['id']}"):
                    comment_body = st.text_input("Add a comment", key=f"comment_{t['id']}")
                    comment_submitted = st.form_submit_button("Post")
                if comment_submitted and comment_body:
                    create_comment(t["id"], profile["id"], comment_body)
                    st.rerun()

# ---------------------------------------------------------------
# Members tab
# ---------------------------------------------------------------
with tab_members:
    members = list_project_members(project_id)
    for m in members:
        person = m.get("profiles") or {}
        st.write(f"- {person.get('full_name', 'Unknown')} ({m['role']})")

    if all_profiles:
        with st.form("add_member"):
            pick = st.selectbox("Add a member", list(profile_map.keys()))
            add_sub = st.form_submit_button("Add")
        if add_sub:
            add_project_member(project_id, profile_map[pick])
            st.rerun()
