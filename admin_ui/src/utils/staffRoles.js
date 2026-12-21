const roleName = (t, role) => {
  if (role === 'manager') return t('staff:role_manager', 'Manager');
  if (role === 'admin') return t('staff:role_admin', 'Admin');
  return t(`staff:${role}`);
};

// The translated names of staff roles, for a sentence: "Driver, Sales agent".
export const roleNames = (t, roles) => roles.map((role) => roleName(t, role)).join(', ');

// A save that went through, but the backend kept some of the roles the admin took away (`kept_roles`).
export const rolesPartlyUpdatedText = (t, keptRoles) => (
  t('staff:roles_partly_updated', 'Saved, but these roles stay: {{roles}}. They cannot be taken away here.', { roles: roleNames(t, keptRoles) })
);
