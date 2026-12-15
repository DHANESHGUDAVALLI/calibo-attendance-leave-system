"""Canonical frontend paths used as notification ``target_route`` values.

These strings are React Router paths declared in ``frontend/src/App.tsx`` — they
are *not* API endpoints. The app shell navigates straight to ``target_route``
when a notification is clicked, so an unknown value would land on the 404 page.

Every emitted route belongs to :data:`ALLOWED_ROUTES`; :data:`ADMIN_ROUTES`
lists the screens guarded by ``ProtectedRoute roles={["ADMIN"]}``.
"""

DASHBOARD = "/dashboard"
ATTENDANCE = "/attendance"
LEAVES = "/leaves"
REPORTS = "/reports"
CHANGE_PASSWORD = "/change-password"

ADMIN_COURSES = "/admin/courses"
ADMIN_BATCHES = "/admin/batches"
ADMIN_TRAINERS = "/admin/trainers"
ADMIN_LEARNERS = "/admin/learners"
ADMIN_HOLIDAYS = "/admin/holidays"
ADMIN_SETTINGS = "/admin/settings"

#: Screens reachable by every authenticated role.
SHARED_ROUTES = frozenset({DASHBOARD, ATTENDANCE, LEAVES, REPORTS, CHANGE_PASSWORD})

#: Screens guarded by ``ProtectedRoute roles={["ADMIN"]}``.
ADMIN_ROUTES = frozenset(
    {ADMIN_COURSES, ADMIN_BATCHES, ADMIN_TRAINERS, ADMIN_LEARNERS, ADMIN_HOLIDAYS, ADMIN_SETTINGS}
)

#: Routes a notification may point at.
ALLOWED_ROUTES = SHARED_ROUTES | ADMIN_ROUTES


def is_allowed_route(route: str) -> bool:
    """True when ``route`` is a known frontend path."""
    return route in ALLOWED_ROUTES
