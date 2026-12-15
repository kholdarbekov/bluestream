import React, { useMemo, useState } from 'react';
import { Link } from 'react-router-dom';
import { Alert, Card, Empty, Result, Spin, Typography, message } from 'antd';
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query';
import { useTranslation } from 'react-i18next';

import useResponsive from '../../hooks/useResponsive';
import settingsService, { CLIENT_SETTINGS_QUERY_KEY, SETTINGS_QUERY_KEY } from '../../services/settingsService';
import { extractApiErrorMessage } from '../../utils/apiError';
import ConfirmChangesModal from './ConfirmChangesModal';
import GroupNav from './GroupNav';
import SaveBar from './SaveBar';
import SettingRow from './SettingRow';
import {
  matchesSearch, own, settingErrorsFrom, valuesEqual, withKey, withoutKey,
} from './settingValues';
import {
  groupDescription, groupLabel, groupLinks, linkLabel, sectionLabel, serviceLabel, settingDescription, settingLabel,
} from './settingWords';

const { Title, Paragraph, Text } = Typography;

// AdminLayout's header is sticky at the top of the window (`.admin-header` in index.css: 64 px, z-index 100); the
// sticky group nav sits below it, not under it.
const ADMIN_HEADER_HEIGHT = 64;

/** Settings of one group, in the backend's order, as `[[section, settings], ...]` in first-appearance order. */
const bySection = (settings) => {
  const sections = new Map();
  settings.forEach((setting) => {
    const section = setting.section || '';
    if (!sections.has(section)) sections.set(section, []);
    sections.get(section).push(setting);
  });
  return [...sections.entries()];
};

/**
 * Admin Settings (spec 2026-12-13 §7): every registered business rule and operating limit, by group. The backend
 * publishes each setting's type, bounds, choices, default, override and effective value; the page edits drafts,
 * reviews them as `old → new` and saves them in one PATCH. A refused value is shown on its row.
 */
const SettingsPage = () => {
  const { t } = useTranslation('settings');
  const queryClient = useQueryClient();
  const responsive = useResponsive();
  const [activeGroup, setActiveGroup] = useState(null);
  const [search, setSearch] = useState('');
  const [drafts, setDrafts] = useState({});
  const [localErrors, setLocalErrors] = useState({});
  const [serverErrors, setServerErrors] = useState({});
  const [generalError, setGeneralError] = useState(null);
  const [confirmOpen, setConfirmOpen] = useState(false);
  // The unfinished text of JSON and list rows, by key: kept here so it survives a row unmounting (group switch,
  // search) together with the local error it earned. Dropped with the row's draft.
  const [raws, setRaws] = useState({});
  const [resettingKey, setResettingKey] = useState(null);

  const { data, isLoading, isError, error } = useQuery({
    queryKey: SETTINGS_QUERY_KEY,
    queryFn: settingsService.list,
  });
  const groups = useMemo(() => data?.groups || [], [data]);
  const settings = useMemo(() => data?.settings || [], [data]);
  const byKey = useMemo(() => Object.fromEntries(settings.map((setting) => [setting.key, setting])), [settings]);
  const currentGroup = activeGroup && groups.some((group) => group.id === activeGroup) ? activeGroup : groups[0]?.id;

  const applyPayload = (payload) => {
    if (payload?.settings) {
      queryClient.setQueryData(SETTINGS_QUERY_KEY, { groups: payload.groups || groups, settings: payload.settings });
    } else {
      queryClient.invalidateQueries({ queryKey: SETTINGS_QUERY_KEY, exact: true });
    }
    queryClient.invalidateQueries({ queryKey: CLIENT_SETTINGS_QUERY_KEY });
  };

  const savedText = (restartRequired, fallback) => (
    restartRequired?.length
      ? t('settings:toast.saved_restart', 'Saved. Takes effect after a restart of: {{services}}', {
        services: restartRequired.map((service) => serviceLabel(service, t)).join(', '),
      })
      : fallback
  );

  const saveMutation = useMutation({
    mutationFn: (changes) => settingsService.update(changes),
    onSuccess: (payload) => {
      applyPayload(payload);
      setDrafts({});
      setLocalErrors({});
      setServerErrors({});
      setGeneralError(null);
      setConfirmOpen(false);
      setRaws({});
      message.success(savedText(payload?.restart_required, t('settings:toast.saved', 'Settings saved')));
    },
    onError: (failure) => {
      setConfirmOpen(false);
      const saveFailed = t('settings:error.save_failed', 'Could not save the settings');
      const errors = Object.entries(settingErrorsFrom(failure, settings.map((setting) => setting.key)));
      // A refusal of a key no row shows (a def added or removed since the page loaded) must still be said.
      const onRows = errors.filter(([key]) => own(byKey, key));
      const elsewhere = errors.filter(([key]) => !own(byKey, key)).map(([key, said]) => `${key}: ${said}`);
      setServerErrors(Object.fromEntries(onRows));
      if (elsewhere.length) {
        setGeneralError(`${saveFailed}: ${elsewhere.join('; ')}`);
      } else {
        setGeneralError(onRows.length ? null : extractApiErrorMessage(failure, saveFailed));
      }
    },
  });

  const resetMutation = useMutation({
    mutationFn: (key) => settingsService.reset([key]),
    onMutate: (key) => setResettingKey(key),
    onSuccess: (payload, key) => {
      applyPayload(payload);
      setDrafts((map) => withoutKey(map, key));
      setLocalErrors((map) => withoutKey(map, key));
      setServerErrors((map) => withoutKey(map, key));
      setRaws((map) => withoutKey(map, key));
      message.success(savedText(payload?.restart_required, t('settings:toast.reset', 'Reset to the default')));
    },
    onSettled: () => setResettingKey(null),
  });

  const changeValue = (setting, value) => {
    setDrafts((map) => (
      valuesEqual(setting.type, value, setting.effective_value) ? withoutKey(map, setting.key) : withKey(map, setting.key, value)
    ));
    setServerErrors((map) => withoutKey(map, setting.key));
  };

  const markInvalid = (setting, text) => {
    setLocalErrors((map) => (text ? withKey(map, setting.key, text) : withoutKey(map, setting.key)));
  };

  const undo = (key) => {
    setDrafts((map) => withoutKey(map, key));
    setLocalErrors((map) => withoutKey(map, key));
    setServerErrors((map) => withoutKey(map, key));
    setRaws((map) => withoutKey(map, key));
  };

  const discardAll = () => {
    setDrafts({});
    setLocalErrors({});
    setServerErrors({});
    setGeneralError(null);
    setRaws({});
  };

  // The unsaved edits: a row whose typed text is not a value yet counts too (and blocks the save).
  const pendingKeys = useMemo(
    () => [...new Set([...Object.keys(drafts), ...Object.keys(localErrors)])].filter((key) => own(byKey, key)),
    [drafts, localErrors, byKey],
  );
  const changes = Object.keys(drafts)
    .filter((key) => own(byKey, key))
    .map((key) => ({ setting: own(byKey, key), value: own(drafts, key) }));

  const searching = search.trim().length > 0;
  const matched = useMemo(
    () => (searching
      ? settings.filter((setting) => matchesSearch(setting, search, settingLabel(setting, t), settingDescription(setting, t)))
      : settings),
    [settings, search, searching, t],
  );

  const counts = useMemo(() => {
    const result = {};
    groups.forEach((group) => { result[group.id] = { modified: 0, unsaved: 0, errors: 0, matches: 0 }; });
    settings.forEach((setting) => {
      const count = result[setting.group];
      if (!count) return;
      if (setting.source === 'override') count.modified += 1;
      if (setting.key in drafts || setting.key in localErrors) count.unsaved += 1;
      if (setting.key in serverErrors || setting.key in localErrors) count.errors += 1;
    });
    matched.forEach((setting) => { if (result[setting.group]) result[setting.group].matches += 1; });
    return result;
  }, [groups, settings, drafts, localErrors, serverErrors, matched]);

  if (isLoading) {
    return <Card><div style={{ textAlign: 'center', padding: 48 }}><Spin /></div></Card>;
  }
  if (isError) {
    return (
      <Result
        status="error"
        title={t('settings:page.load_failed', 'Could not load the settings')}
        subTitle={extractApiErrorMessage(error, '')}
      />
    );
  }

  const renderRow = (setting) => (
    <SettingRow
      key={setting.key}
      setting={setting}
      value={setting.key in drafts ? own(drafts, setting.key) : setting.effective_value}
      raw={own(raws, setting.key)}
      onRaw={(text) => setRaws((map) => withKey(map, setting.key, text))}
      hasDraft={setting.key in drafts || setting.key in localErrors}
      error={own(localErrors, setting.key) || own(serverErrors, setting.key)}
      onChange={(value) => changeValue(setting, value)}
      onInvalid={(text) => markInvalid(setting, text)}
      onUndo={() => undo(setting.key)}
      onReset={() => resetMutation.mutate(setting.key)}
      resetting={resettingKey === setting.key}
      t={t}
    />
  );

  const renderSections = (groupId, groupSettings) => bySection(groupSettings).map(([section, rows]) => (
    <div key={section || 'general'} style={{ marginBottom: 20 }}>
      {section && <Title level={5} style={{ marginBottom: 0, marginTop: 8 }}>{sectionLabel(groupId, section, t)}</Title>}
      {rows.map(renderRow)}
    </div>
  ));

  const renderGroupHeader = (group, level = 4) => (
    <div style={{ marginBottom: 8 }}>
      <Title level={level} style={{ marginBottom: 4 }}>{groupLabel(group, t)}</Title>
      {groupDescription(group, t) && <Paragraph type="secondary" style={{ marginBottom: 4 }}>{groupDescription(group, t)}</Paragraph>}
      {groupLinks(group).length > 0 && (
        <div style={{ display: 'flex', flexWrap: 'wrap', gap: 12, alignItems: 'center' }}>
          <Text type="secondary">{t('settings:group.also_on', 'Also set on:')}</Text>
          {groupLinks(group).map((link) => <Link key={link.path} to={link.path}>{linkLabel(group, link, t)}</Link>)}
        </div>
      )}
    </div>
  );

  let body;
  if (searching) {
    body = matched.length === 0
      ? <Empty description={t('settings:search.no_results', 'No setting matches your search')} />
      : groups
        .filter((group) => matched.some((setting) => setting.group === group.id))
        .map((group) => (
          <div key={group.id} style={{ marginBottom: 24 }}>
            {renderGroupHeader(group, 5)}
            {renderSections(group.id, matched.filter((setting) => setting.group === group.id))}
          </div>
        ));
  } else {
    const group = groups.find((entry) => entry.id === currentGroup);
    const groupSettings = settings.filter((setting) => setting.group === currentGroup);
    body = group ? (
      <>
        {renderGroupHeader(group)}
        {groupSettings.length === 0
          ? <Empty description={t('settings:group.empty', 'No settings in this group yet')} />
          : renderSections(group.id, groupSettings)}
      </>
    ) : <Empty />;
  }

  return (
    <div>
      <div style={{ marginBottom: 16 }}>
        <Title level={2} style={{ marginBottom: 4 }}>{t('settings:page.title', 'Settings')}</Title>
        <Paragraph type="secondary" style={{ marginBottom: 0 }}>
          {t(
            'settings:page.description',
            'Business rules and operating limits. A change applies to every service within seconds, or after the restart its row names.',
          )}
        </Paragraph>
      </div>
      {generalError && (
        <Alert type="error" showIcon closable message={generalError} onClose={() => setGeneralError(null)} style={{ marginBottom: 16 }} />
      )}
      <div style={{ display: 'flex', flexWrap: 'wrap', gap: 16, alignItems: 'flex-start' }}>
        <Card
          size="small"
          style={{
            flex: '0 0 260px',
            maxWidth: '100%',
            // On the drawer layout the nav wraps above the rows; sticking it there would cover them.
            ...(responsive.shouldUseDrawerNavigation ? {} : { position: 'sticky', top: ADMIN_HEADER_HEIGHT + 16 }),
          }}
        >
          <GroupNav
            groups={groups}
            counts={counts}
            activeGroup={currentGroup}
            onSelect={(id) => { setActiveGroup(id); setSearch(''); }}
            search={search}
            onSearch={setSearch}
            t={t}
          />
        </Card>
        <Card style={{ flex: '1 1 480px', minWidth: 0 }}>
          {body}
        </Card>
      </div>
      <SaveBar
        count={pendingKeys.length}
        blocked={Object.keys(localErrors).length > 0}
        saving={saveMutation.isPending}
        onDiscard={discardAll}
        onSave={() => setConfirmOpen(true)}
        t={t}
      />
      <ConfirmChangesModal
        open={confirmOpen}
        changes={changes}
        saving={saveMutation.isPending}
        onConfirm={() => saveMutation.mutate(Object.fromEntries(changes.map(({ setting, value }) => [setting.key, value])))}
        onCancel={() => setConfirmOpen(false)}
        t={t}
      />
    </div>
  );
};

export default SettingsPage;
