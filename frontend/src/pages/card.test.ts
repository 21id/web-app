import { describe, expect, it } from 'vitest'
import type { Student } from '../api'
import { machineReadableLines } from './card'

describe('card machine-readable lines', () => {
  it('uses the Latin spelling of a name even when the profile holds the Cyrillic one', () => {
    const student = { nickname: 'testanna', name: 'Анна', surname: 'Тестова', school_name: 'Anna', school_surname: 'Testova' } as Student
    expect(machineReadableLines(student, { student_id: '00 001 001', document: 'DTAS 000001', spic: '12345' })).toEqual([
      'I<S21<DTAS000001<00001001<<<<<',
      'TAS<TESTANNA<<<<<<<<<<<<<<<<<X',
      'TESTOVA<ANNA<<<<<<<<<<<<<<<<<<',
    ])
  })
})
