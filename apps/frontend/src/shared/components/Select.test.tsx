import { FormControl, FormErrorMessage, FormLabel } from '@chakra-ui/react';
import { screen, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { useState } from 'react';
import { describe, expect, it, vi } from 'vitest';

import { chooseOption, renderWithProviders } from '../../test/utils';
import { Select, type SelectOption } from './Select';

const FRUITS: SelectOption[] = [
  { value: 'apple', label: 'Apple' },
  { value: 'banana', label: 'Banana', disabled: true },
  { value: 'cherry', label: 'Cherry', description: 'Red' },
  { value: 'blueberry', label: 'Blueberry' },
];

function Controlled({
  onChange,
  initial = 'apple',
  ...props
}: {
  onChange?: (value: string) => void;
  initial?: string;
  placeholder?: string;
  isDisabled?: boolean;
  name?: string;
}) {
  const [value, setValue] = useState(initial);
  return (
    <FormControl isInvalid={false}>
      <FormLabel>Fruit</FormLabel>
      <Select
        options={FRUITS}
        value={value}
        onChange={(next) => {
          setValue(next);
          onChange?.(next);
        }}
        {...props}
      />
    </FormControl>
  );
}

describe('Select', () => {
  it('is a combobox named by its label that shows the chosen option', () => {
    renderWithProviders(<Controlled />);
    const combobox = screen.getByRole('combobox', { name: 'Fruit' });
    expect(combobox).toHaveTextContent('Apple');
    expect(combobox).toHaveAttribute('aria-expanded', 'false');
    expect(combobox).toHaveAttribute('aria-haspopup', 'listbox');
    expect(screen.queryByRole('listbox')).not.toBeInTheDocument();
  });

  it('opens a listbox on click and chooses an option with the mouse', async () => {
    const user = userEvent.setup();
    const onChange = vi.fn();
    renderWithProviders(<Controlled onChange={onChange} />);
    const combobox = screen.getByRole('combobox', { name: 'Fruit' });
    await user.click(combobox);
    const listbox = screen.getByRole('listbox', { name: 'Fruit' });
    expect(combobox).toHaveAttribute('aria-expanded', 'true');
    expect(combobox).toHaveAttribute('aria-controls', listbox.id);
    expect(within(listbox).getByRole('option', { name: 'Apple' })).toHaveAttribute('aria-selected', 'true');
    await user.click(within(listbox).getByRole('option', { name: /Cherry/ }));
    expect(onChange).toHaveBeenCalledWith('cherry');
    expect(combobox).toHaveTextContent('Cherry');
    expect(screen.queryByRole('listbox')).not.toBeInTheDocument();
    expect(combobox).toHaveFocus();
  });

  it('works with the keyboard and skips disabled options', async () => {
    const user = userEvent.setup();
    const onChange = vi.fn();
    renderWithProviders(<Controlled onChange={onChange} />);
    const combobox = screen.getByRole('combobox', { name: 'Fruit' });
    combobox.focus();
    await user.keyboard('{ArrowDown}');
    expect(screen.getByRole('listbox')).toBeInTheDocument();
    const active = () => document.getElementById(combobox.getAttribute('aria-activedescendant') ?? '');
    expect(active()).toHaveTextContent('Apple');
    await user.keyboard('{ArrowDown}');
    // Banana is disabled.
    expect(active()).toHaveTextContent('Cherry');
    await user.keyboard('{End}');
    expect(active()).toHaveTextContent('Blueberry');
    await user.keyboard('{Home}');
    expect(active()).toHaveTextContent('Apple');
    await user.keyboard('{ArrowUp}');
    expect(active()).toHaveTextContent('Apple');
    await user.keyboard('{ArrowDown}{Enter}');
    expect(onChange).toHaveBeenCalledWith('cherry');
    expect(screen.queryByRole('listbox')).not.toBeInTheDocument();
  });

  it('closes on Escape without a change and ignores a click on a disabled option', async () => {
    const user = userEvent.setup();
    const onChange = vi.fn();
    renderWithProviders(<Controlled onChange={onChange} />);
    const combobox = screen.getByRole('combobox', { name: 'Fruit' });
    await user.click(combobox);
    await user.click(screen.getByRole('option', { name: 'Banana' }));
    expect(screen.getByRole('option', { name: 'Banana' })).toHaveAttribute('aria-disabled', 'true');
    expect(onChange).not.toHaveBeenCalled();
    await user.keyboard('{ArrowDown}{Escape}');
    expect(screen.queryByRole('listbox')).not.toBeInTheDocument();
    expect(onChange).not.toHaveBeenCalled();
    expect(combobox).toHaveTextContent('Apple');
  });

  it('jumps to an option by typing its first letters', async () => {
    const user = userEvent.setup();
    const onChange = vi.fn();
    renderWithProviders(<Controlled onChange={onChange} />);
    screen.getByRole('combobox', { name: 'Fruit' }).focus();
    await user.keyboard('bl');
    await user.keyboard('{Enter}');
    expect(onChange).toHaveBeenCalledWith('blueberry');
  });

  it('closes on a click outside', async () => {
    const user = userEvent.setup();
    renderWithProviders(
      <>
        <Controlled />
        <button type="button">Elsewhere</button>
      </>,
    );
    await user.click(screen.getByRole('combobox', { name: 'Fruit' }));
    await user.click(screen.getByRole('button', { name: 'Elsewhere' }));
    expect(screen.queryByRole('listbox')).not.toBeInTheDocument();
  });

  it('shows the placeholder without a value and sends the value with a form', async () => {
    const user = userEvent.setup();
    const { container } = renderWithProviders(<Controlled initial="" placeholder="Choose…" name="fruit" />);
    const combobox = screen.getByRole('combobox', { name: 'Fruit' });
    expect(combobox).toHaveTextContent('Choose…');
    expect(container.querySelector('input[name="fruit"]')).toHaveValue('');
    await chooseOption(user, combobox, 'blueberry');
    expect(container.querySelector('input[name="fruit"]')).toHaveValue('blueberry');
  });

  it('does not open when disabled', async () => {
    const user = userEvent.setup();
    renderWithProviders(<Controlled isDisabled />);
    const combobox = screen.getByRole('combobox', { name: 'Fruit' });
    expect(combobox).toBeDisabled();
    await user.click(combobox);
    expect(screen.queryByRole('listbox')).not.toBeInTheDocument();
  });

  it('takes the invalid state and the error description from the FormControl', () => {
    renderWithProviders(
      <FormControl isInvalid>
        <FormLabel>Fruit</FormLabel>
        <Select options={FRUITS} value="" onChange={vi.fn()} />
        <FormErrorMessage>Choose a fruit</FormErrorMessage>
      </FormControl>,
    );
    const combobox = screen.getByRole('combobox', { name: 'Fruit' });
    expect(combobox).toHaveAttribute('aria-invalid', 'true');
    expect(combobox).toHaveAccessibleDescription('Choose a fruit');
  });

  it('can be named with aria-label outside a form', async () => {
    const user = userEvent.setup();
    renderWithProviders(<Select aria-label="Status" options={FRUITS} value="cherry" onChange={vi.fn()} />);
    await user.click(screen.getByRole('combobox', { name: 'Status' }));
    expect(screen.getByRole('listbox', { name: 'Status' })).toBeInTheDocument();
  });
});
