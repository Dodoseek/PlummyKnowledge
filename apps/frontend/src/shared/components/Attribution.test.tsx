import { screen } from '@testing-library/react';
import { afterEach, describe, expect, it } from 'vitest';

import { config } from '../config/env';
import { renderWithProviders } from '../../test/utils';
import { AuthorLink, VersionLine } from './Attribution';

const SHOW_AUTHOR_LINK = config.showAuthorLink;

afterEach(() => {
  config.showAuthorLink = SHOW_AUTHOR_LINK;
});

describe('VersionLine', () => {
  it('shows the version and links to the repository in a new tab', () => {
    renderWithProviders(<VersionLine />);
    expect(screen.getByTestId('app-version')).toHaveTextContent(`v${config.appVersion}`);
    const link = screen.getByRole('link', { name: 'Source code on GitHub' });
    expect(link).toHaveAttribute('href', 'https://github.com/Dodoseek/PlummyKnowledge');
    expect(link).toHaveAttribute('target', '_blank');
    expect(link).toHaveAttribute('rel', 'noopener noreferrer');
  });

  it('keeps the repository link when the author link is turned off', () => {
    config.showAuthorLink = false;
    renderWithProviders(<VersionLine />);
    expect(screen.getByTestId('repository-link')).toBeInTheDocument();
  });
});

describe('AuthorLink', () => {
  it("links to the author's site in a new tab", () => {
    renderWithProviders(<AuthorLink />);
    const link = screen.getByRole('link', { name: 'Made by Andrey Glushnev' });
    expect(link).toHaveAttribute('href', 'https://plummycode.ru');
    expect(link).toHaveAttribute('target', '_blank');
    expect(link).toHaveAttribute('rel', 'noopener noreferrer');
  });

  it('renders nothing when the build turns it off', () => {
    config.showAuthorLink = false;
    renderWithProviders(<AuthorLink />);
    expect(screen.queryByTestId('author-link')).not.toBeInTheDocument();
  });
});
