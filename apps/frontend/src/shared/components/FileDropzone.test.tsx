import { FormControl, FormLabel } from '@chakra-ui/react';
import { fireEvent, screen, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { useState } from 'react';
import { describe, expect, it, vi } from 'vitest';

import { renderWithProviders } from '../../test/utils';
import { acceptsName } from '../files';
import { FileDropzone } from './FileDropzone';

function Picker({
  onChange,
  isDisabled = false,
}: {
  onChange?: (files: File[]) => void;
  isDisabled?: boolean;
}) {
  const [files, setFiles] = useState<File[]>([]);
  return (
    <FormControl>
      <FormLabel>Files</FormLabel>
      <FileDropzone
        files={files}
        onChange={(next) => {
          setFiles(next);
          onChange?.(next);
        }}
        multiple
        accept=".pdf,.md"
        isDisabled={isDisabled}
        formatSize={(bytes) => `${String(bytes)} B`}
      />
    </FormControl>
  );
}

const md = (name = 'a.md', body = '# A') => new File([body], name, { type: 'text/markdown' });

describe('FileDropzone', () => {
  it('keeps the labelled file input and offers a styled button instead of the native control', () => {
    renderWithProviders(<Picker />);
    expect(screen.getByLabelText('Files')).toHaveAttribute('type', 'file');
    expect(screen.getByRole('button', { name: 'Choose files' })).toBeInTheDocument();
    expect(screen.getByText('Drag files here')).toBeInTheDocument();
  });

  it('lists chosen files with sizes, adds more without duplicates and removes one', async () => {
    const user = userEvent.setup();
    renderWithProviders(<Picker />);
    const input = screen.getByLabelText('Files');
    const first = md();
    await user.upload(input, [first, md('b.pdf', 'xx')]);
    await user.upload(input, [first]);
    const list = within(screen.getByRole('list', { name: 'Chosen files' }));
    expect(list.getAllByRole('listitem')).toHaveLength(2);
    expect(list.getByText('2 B')).toBeInTheDocument();
    await user.click(list.getByRole('button', { name: 'Remove a.md' }));
    expect(screen.getByRole('list', { name: 'Chosen files' })).not.toHaveTextContent('a.md');
  });

  it('takes dropped files and skips types the field does not accept', () => {
    const onChange = vi.fn();
    renderWithProviders(<Picker onChange={onChange} />);
    const zone = screen.getByTestId('file-dropzone');
    fireEvent.dragOver(zone, { dataTransfer: { files: [] } });
    expect(zone).toHaveAttribute('data-dragging', 'true');
    fireEvent.drop(zone, { dataTransfer: { files: [md(), new File(['x'], 'run.exe')] } });
    expect(zone).not.toHaveAttribute('data-dragging');
    expect(onChange).toHaveBeenCalledWith([expect.objectContaining({ name: 'a.md' })]);
    expect(screen.getByTestId('dropzone-skipped')).toHaveTextContent('run.exe');
  });

  it('ignores a drop while disabled', () => {
    const onChange = vi.fn();
    renderWithProviders(<Picker onChange={onChange} isDisabled />);
    fireEvent.drop(screen.getByTestId('file-dropzone'), { dataTransfer: { files: [md()] } });
    expect(onChange).not.toHaveBeenCalled();
    expect(screen.getByRole('button', { name: 'Choose files' })).toBeDisabled();
  });

  it('matches extensions without regard to case', () => {
    expect(acceptsName('.pdf,.md', 'REPORT.PDF')).toBe(true);
    expect(acceptsName('.pdf,.md', 'notes.txt')).toBe(false);
    expect(acceptsName('', 'anything.bin')).toBe(true);
  });
});
