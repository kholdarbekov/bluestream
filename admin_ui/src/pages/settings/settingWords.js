/**
 * The Settings page's words for what the backend publishes. Every registry string is read through the `settings`
 * namespace (category `ui_settings`) with the registry's English as the fallback, so a key the seed has not written
 * yet still reads in English:
 *   setting.<KEY>.label | .description | .warning, group.<id>.label | .description, group.<id>.link.<slug>,
 *   section.<group>.<slug>,
 *   unit.<unit>, service.<name>.
 */
import { SERVICE_LABELS, sectionSlug } from './settingValues';

export const settingLabel = (setting, t) => t(`settings:setting.${setting.key}.label`, setting.label || setting.key);

export const settingDescription = (setting, t) => (
  setting.description ? t(`settings:setting.${setting.key}.description`, setting.description) : ''
);

export const settingWarning = (setting, t) => (
  setting.warning ? t(`settings:setting.${setting.key}.warning`, setting.warning) : ''
);

export const unitLabel = (setting, t) => (setting.unit ? t(`settings:unit.${setting.unit}`, setting.unit) : '');

export const serviceLabel = (service, t) => t(`settings:service.${service}`, SERVICE_LABELS.get(service) || service);

export const restartText = (services, t) => {
  const names = (services || []).map((service) => serviceLabel(service, t)).join(', ');
  return names
    ? t('settings:tag.restart', 'Restart: {{services}}', { services: names })
    : t('settings:tag.restart_any', 'Applies after restart');
};

export const groupLabel = (group, t) => t(`settings:group.${group.id}.label`, group.label || group.id);

export const groupDescription = (group, t) => (
  group.description ? t(`settings:group.${group.id}.description`, group.description) : ''
);

// A section is a slug in the registry (`cash_on_delivery`); its English fallback reads "Cash on delivery".
const humanize = (section) => {
  const words = String(section || 'general').replace(/_/g, ' ').trim();
  return words.charAt(0).toUpperCase() + words.slice(1);
};

export const sectionLabel = (groupId, section, t) => (
  t(`settings:section.${groupId}.${sectionSlug(section)}`, humanize(section))
);

/** The dedicated admin pages a group links to (`related_pages`, shared/settings/groups.py). */
export const groupLinks = (group) => group.related_pages || group.links || [];

export const linkLabel = (group, link, t) => {
  const fallback = link.label || link.path;
  if (link.slug) return t(`settings:group.${group.id}.link.${link.slug}`, fallback);
  if (link.label_key) return t(link.label_key.includes(':') ? link.label_key : `settings:${link.label_key}`, fallback);
  return fallback;
};
