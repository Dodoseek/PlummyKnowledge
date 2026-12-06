import {
  Box,
  Button,
  Flex,
  IconButton,
  List,
  ListItem,
  Text,
  useFormControl,
  VisuallyHidden,
} from '@chakra-ui/react';
import { useRef, useState, type DragEvent } from 'react';

import { useI18n } from '../../i18n/context';
import { acceptsName } from '../files';
import { CloseIcon, CloudUploadIcon, DocumentIcon } from './icons';

function sameFile(a: File, b: File): boolean {
  return a.name === b.name && a.size === b.size && a.lastModified === b.lastModified;
}

/**
 * The design system's file picker: a drop area with a "Choose files" button and the chosen files below, each
 * with its size and a button to remove it. The native input stays (hidden) for the label, the keyboard and the
 * browser's file dialog. The extension filter is only a convenience: the server checks the content.
 */
export function FileDropzone({
  files,
  onChange,
  accept = '',
  multiple = false,
  formatSize,
  ...field
}: {
  files: File[];
  onChange: (files: File[]) => void;
  accept?: string;
  multiple?: boolean;
  formatSize: (bytes: number) => string;
  id?: string;
  isDisabled?: boolean;
}) {
  const { t } = useI18n();
  const control = useFormControl<HTMLInputElement>(field);
  const input = useRef<HTMLInputElement>(null);
  const [dragging, setDragging] = useState(false);
  const [skipped, setSkipped] = useState<string[]>([]);
  const disabled = control.disabled;

  const add = (incoming: File[]) => {
    const accepted = incoming.filter((file) => acceptsName(accept, file.name));
    setSkipped(incoming.filter((file) => !acceptsName(accept, file.name)).map((file) => file.name));
    if (accepted.length === 0) return;
    if (!multiple) {
      onChange(accepted.slice(0, 1));
      return;
    }
    onChange([...files, ...accepted.filter((file) => !files.some((known) => sameFile(known, file)))]);
  };

  const onDrop = (event: DragEvent<HTMLDivElement>) => {
    event.preventDefault();
    setDragging(false);
    if (disabled) return;
    add(Array.from(event.dataTransfer.files));
  };

  return (
    <Box>
      <VisuallyHidden>
        <input
          ref={input}
          type="file"
          id={control.id}
          multiple={multiple}
          accept={accept}
          disabled={disabled}
          aria-describedby={control['aria-describedby']}
          tabIndex={-1}
          onChange={(event) => {
            add(Array.from(event.target.files ?? []));
            // The same file can be chosen again after it was removed.
            event.target.value = '';
          }}
        />
      </VisuallyHidden>
      <Flex
        data-testid="file-dropzone"
        data-dragging={dragging || undefined}
        direction="column"
        align="center"
        justify="center"
        gap={2}
        px={4}
        py={6}
        textAlign="center"
        borderWidth="1.5px"
        borderStyle="dashed"
        borderColor={dragging ? 'brand.500' : 'border.strong'}
        borderRadius="xl"
        bg={dragging ? 'bg.active' : 'bg.sidebar'}
        transition="background 100ms ease-out, border-color 100ms ease-out"
        opacity={disabled ? 0.6 : 1}
        onDragOver={(event) => {
          event.preventDefault();
          if (!disabled) setDragging(true);
        }}
        onDragLeave={() => {
          setDragging(false);
        }}
        onDrop={onDrop}
      >
        <Flex
          boxSize={12}
          borderRadius="full"
          bg="bg.active"
          color="fg.accent"
          align="center"
          justify="center"
        >
          <CloudUploadIcon boxSize={6} />
        </Flex>
        <Text fontWeight={700}>{t('dropzone.prompt')}</Text>
        <Button
          variant="secondary"
          size="sm"
          isDisabled={disabled}
          onClick={() => {
            input.current?.click();
          }}
        >
          {multiple ? t('dropzone.chooseFiles') : t('dropzone.chooseFile')}
        </Button>
      </Flex>
      {skipped.length > 0 && (
        <Text mt={2} fontSize="sm" color="status.danger" data-testid="dropzone-skipped">
          {t('dropzone.skipped', { names: skipped.join(', ') })}
        </Text>
      )}
      {files.length > 0 && (
        <List mt={3} spacing={1.5} aria-label={t('dropzone.chosen')}>
          {files.map((file) => (
            <ListItem
              key={`${file.name}:${String(file.size)}:${String(file.lastModified)}`}
              display="flex"
              alignItems="center"
              gap={3}
              px={3}
              py={2}
              borderWidth="1px"
              borderColor="border.subtle"
              borderRadius="lg"
              bg="bg.surface"
            >
              <DocumentIcon boxSize={5} color="fg.accent" flexShrink={0} />
              <Text flex="1" minW={0} fontSize="sm" noOfLines={1} title={file.name}>
                {file.name}
              </Text>
              <Text fontSize="xs" color="fg.subtle" flexShrink={0}>
                {formatSize(file.size)}
              </Text>
              <IconButton
                aria-label={t('dropzone.remove', { name: file.name })}
                icon={<CloseIcon boxSize={4} />}
                size="xs"
                variant="ghost"
                isDisabled={disabled}
                onClick={() => {
                  onChange(files.filter((known) => !sameFile(known, file)));
                }}
              />
            </ListItem>
          ))}
        </List>
      )}
    </Box>
  );
}
