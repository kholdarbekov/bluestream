/**
 * The one box the office types a reason in (spec 2026-12-16 §5.4): Cancel transfer, Take off this trip, Close without
 * an answer. The pages give it the words and the call; it keeps the reason, the refusal and the button's state.
 */
import React, { useState } from 'react';
import { render, screen, waitFor, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { message } from 'antd';

import OfficeReasonModal from '../../components/staff/OfficeReasonModal';

vi.mock('react-i18next', () => ({
  useTranslation: () => ({ t: (key, opts) => opts?.defaultValue ?? key }),
}));

const REFUSAL = 'This was already answered or closed. The list is up to date now.';

// A page as the two real ones are: a button opens the modal, the modal's `onClose` closes it.
const Page = (props) => {
  const [open, setOpen] = useState(false);
  return (
    <>
      <button type="button" onClick={() => setOpen(true)}>open it</button>
      <OfficeReasonModal
        open={open}
        title="Cancel transfer"
        text="The units go back to Aziz's van."
        okText="Cancel transfer"
        doneText="Transfer cancelled"
        errorText={() => REFUSAL}
        onClose={() => setOpen(false)}
        {...props}
      />
    </>
  );
};

const setup = async (props) => {
  const onSubmit = props.onSubmit;
  const onSettled = vi.fn();
  const user = userEvent.setup();
  render(<Page onSettled={onSettled} {...props} />);
  await user.click(screen.getByRole('button', { name: 'open it' }));
  const box = within((await screen.findByText('Cancel transfer', { selector: '.ant-modal-title' })).closest('.ant-modal-content'));
  return { user, box, onSubmit, onSettled };
};
const isOpen = () => {
  const wrap = document.querySelector('.ant-modal-wrap');
  return Boolean(wrap) && wrap.style.display !== 'none';
};
// A toast outlives the test that raised it.
afterEach(() => message.destroy());

const mainButton = (box) => box.getByRole('button', { name: 'Cancel transfer' });

describe('OfficeReasonModal', () => {
  it('sends the trimmed reason once', async () => {
    const { user, box, onSubmit, onSettled } = await setup({ onSubmit: vi.fn().mockResolvedValue({}) });

    expect(box.getByText("The units go back to Aziz's van.")).toBeInTheDocument();
    await user.type(box.getByLabelText('Reason'), '  Aziz left  ');
    await user.dblClick(mainButton(box));

    expect(await screen.findByText('Transfer cancelled')).toBeInTheDocument();
    expect(onSubmit.mock.calls).toEqual([['Aziz left']]);
    expect(onSettled).toHaveBeenCalledTimes(1);
    await waitFor(() => expect(isOpen()).toBe(false));
  });

  it('keeps the button off under 3 characters', async () => {
    const { user, box, onSubmit } = await setup({ onSubmit: vi.fn().mockResolvedValue({}) });
    const reason = box.getByLabelText('Reason');

    expect(mainButton(box)).toBeDisabled();
    expect(box.getByText('Write at least 3 characters')).toBeInTheDocument();
    // Spaces are not characters of a reason.
    await user.type(reason, ' ab ');
    expect(mainButton(box)).toBeDisabled();
    await user.clear(reason);
    await user.type(reason, 'abc');
    expect(mainButton(box)).toBeEnabled();
    expect(box.queryByText('Write at least 3 characters')).toBeNull();
    expect(onSubmit).not.toHaveBeenCalled();
  });

  it('stops at 500 characters and shows the count', async () => {
    const { user, box } = await setup({ onSubmit: vi.fn() });
    const reason = box.getByLabelText('Reason');

    await user.click(reason);
    await user.paste('x'.repeat(600));
    expect(reason.value).toHaveLength(500);
    expect(reason.closest('.ant-input-affix-wrapper').querySelector('.ant-input-data-count')).toHaveTextContent('500 / 500');
  });

  it('keeps the reason and shows the refusal', async () => {
    const error = new Error('409');
    const errorText = vi.fn(() => REFUSAL);
    const { user, box, onSettled } = await setup({ onSubmit: vi.fn().mockRejectedValue(error), errorText });

    await user.type(box.getByLabelText('Reason'), 'Aziz left');
    await user.click(mainButton(box));

    expect(await box.findByText(REFUSAL)).toBeInTheDocument();
    expect(errorText).toHaveBeenCalledWith(error);
    expect(isOpen()).toBe(true);
    expect(box.getByLabelText('Reason')).toHaveValue('Aziz left');
    expect(onSettled).toHaveBeenCalledTimes(1);
    expect(screen.queryByText('Transfer cancelled', { selector: '.ant-message *' })).toBeNull();
  });

  it('shows no second error when errorText is null', async () => {
    const { user, box, onSettled } = await setup({ onSubmit: vi.fn().mockRejectedValue(new Error('500')), errorText: () => null });

    await user.type(box.getByLabelText('Reason'), 'Aziz left');
    await user.click(mainButton(box));

    await waitFor(() => expect(onSettled).toHaveBeenCalledTimes(1));
    expect(box.queryByRole('alert')).toBeNull();
    expect(isOpen()).toBe(true);
    expect(box.getByLabelText('Reason')).toHaveValue('Aziz left');
  });

  it('starts empty when opened again', async () => {
    const { user, box } = await setup({ onSubmit: vi.fn().mockRejectedValue(new Error('409')) });

    await user.type(box.getByLabelText('Reason'), 'Aziz left');
    await user.click(mainButton(box));
    await box.findByText(REFUSAL);
    await user.click(box.getByRole('button', { name: 'Back' }));
    await waitFor(() => expect(isOpen()).toBe(false));
    await user.click(screen.getByRole('button', { name: 'open it' }));

    await waitFor(() => expect(isOpen()).toBe(true));
    const again = within(document.querySelector('.ant-modal-content'));
    expect(again.getByLabelText('Reason')).toHaveValue('');
    expect(again.queryByText(REFUSAL)).toBeNull();
    expect(mainButton(again)).toBeDisabled();
  });
});
